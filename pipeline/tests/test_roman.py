"""The Roman WFI imaging arm: names, flags, the field table and config
routing, the canonical file and its adapter, and the step numerics on
synthetic frames and small synthetic chips (no Level 2 data, no romancal)."""

import os
from pathlib import Path

import astropy.units as u
import numpy as np
import pytest
from astropy import coordinates as coord
from astropy.io import fits
from astropy.modeling import models
from astropy.time import Time

from campfire_pipeline.common import cfp
from campfire_pipeline.config import get_step_config, load_config
from campfire_pipeline.imaging import exposure as seam
from campfire_pipeline.nircam import association
from campfire_pipeline.nircam.field import Field
from campfire_pipeline.roman import constants, readout
from campfire_pipeline.roman import exposure as rx
from campfire_pipeline.roman.field import RomanField
from campfire_pipeline.roman.steps import bkg, ingest

VISIT = 'r0034201001001001001'


# --- helpers ----------------------------------------------------------------

def tan_gwcs(ra=10.0, dec=-45.0, crpix=(48.0, 48.0), shape=(96, 96),
             scale=constants.PIXEL_SCALE_ARCSEC / 3600.0):
    """A north-up tangent-plane gwcs, detector -> world."""
    import gwcs
    from gwcs import coordinate_frames as cf
    det = cf.Frame2D(name='detector', axes_order=(0, 1), unit=(u.pix, u.pix))
    world = cf.CelestialFrame(reference_frame=coord.ICRS(), name='world',
                              unit=(u.deg, u.deg))
    transform = ((models.Shift(-crpix[0]) & models.Shift(-crpix[1]))
                 | (models.Scale(-scale) & models.Scale(scale))
                 | models.Pix2Sky_TAN()
                 | models.RotateNative2Celestial(ra, dec, 180.0))
    wcs = gwcs.WCS([(det, transform), (world, None)])
    wcs.bounding_box = ((-0.5, shape[1] - 0.5), (-0.5, shape[0] - 0.5))
    return wcs


PIXAR_SR = float((constants.PIXEL_SCALE_ARCSEC * u.arcsec).to(u.rad).value ** 2)


def write_exposure(directory, exposure, detector, sci, *, wcs=None, sigma=0.02,
                   dq=None, filt='F087'):
    """A canonical file with the cards the adapter and the chip read."""
    path = os.path.join(str(directory), f'{VISIT}_{exposure:04d}_{detector}.fits')
    sci = np.asarray(sci, dtype=np.float32)
    var = np.full(sci.shape, sigma ** 2, dtype=np.float32)
    rx.write_canonical(
        path, sci=sci, err=np.sqrt(var), var_rnoise=var,
        var_poisson=np.zeros_like(var),
        dq=np.zeros(sci.shape, np.uint32) if dq is None else dq,
        wcs=wcs if wcs is not None else tan_gwcs(shape=sci.shape),
        primary_cards=[('TELESCOP', 'ROMAN', ''), ('INSTRUME', 'WFI', ''),
                       ('DETECTOR', detector.upper(), ''), ('FILTER', filt, ''),
                       ('EXP_TYPE', 'WFI_IMAGE', ''), ('PROGRAM', '00342', ''),
                       ('XPOSURE', 294.0, ''), ('EFFEXPTM', 294.0, ''),
                       ('EXPSTART', 61000.0, ''), ('EXPMID', 61000.002, ''),
                       ('EXPEND', 61000.004, '')],
        sci_cards=[('BUNIT', 'MJy/sr', ''), ('PHOTMJSR', 0.82, ''),
                   ('PIXAR_SR', PIXAR_SR, ''), ('V2_REF', 0.0, ''),
                   ('V3_REF', 0.0, ''), ('ROLL_REF', 0.0, '')])
    return path


def _fake_l2_reader(monkeypatch, types=None, footprints=None):
    """Make the disk index read a placeholder Level 2 file as science
    imaging (or *types*[name]) with footprint *footprints*[name]."""
    from campfire_pipeline.roman import disk_index

    def read(path):
        st = os.stat(path)
        name = disk_index.l2_name(path)
        return {'name': name, 'path': str(path), 'size': st.st_size,
                'mtime_ns': st.st_mtime_ns, 'file_date': '2026-12-01T00:00:00',
                'cal_version': '1.2.0', 'crds_context': 'roman_0104.pmap',
                'exposure_type': (types or {}).get(name, 'WFI_IMAGE'),
                'footprint': (footprints or {}).get(name, '')}
    monkeypatch.setattr(disk_index, 'read_file', read)


# --- names -------------------------------------------------------------------

def test_level2_name_and_canonical_name():
    name = f'{VISIT}_0002_wfi11_f087_cal.asdf'
    assert rx.parse_l2_name('/some/dir/' + name) == {
        'exposure': f'{VISIT}_0002', 'program': '00342', 'detector': 'wfi11',
        'filter': 'f087'}
    assert rx.canonical_name(name) == f'{VISIT}_0002_wfi11.fits'
    assert rx.parse_l2_name('jw01727001001_02101_00001_nrca1_rate.fits') is None
    with pytest.raises(ValueError, match='not a Roman WFI Level 2'):
        rx.canonical_name(f'{VISIT}_0002_wfi11_f087_wcs.asdf')


def test_shared_code_reads_exposure_visit_and_program_from_the_name():
    from campfire_pipeline.nircam.steps.outlier import _program_id

    path = f'/x/{VISIT}_0002_wfi11.fits'
    assert association.exposure_key(path) == f'{VISIT}_0002'
    assert association.detector_of(path) == 'wfi11'
    assert _program_id(path) == '00342'
    assert _program_id('/x/jw01727001001_02101_00001_nrca1.fits') == '01727'


# --- detector geometry and flags ----------------------------------------------

def test_amplifier_columns_of_the_trimmed_image():
    cols = constants.amp_columns()
    widths = [c.stop - c.start for c in cols]
    assert len(cols) == 32 and cols[0].start == 0 and cols[-1].stop == 4088
    assert widths[0] == widths[-1] == 124 and set(widths[1:-1]) == {128}
    assert all(a.stop == b.start for a, b in zip(cols[:-1], cols[1:]))
    index = constants.amp_index()
    assert index[0] == 0 and index[123] == 0 and index[124] == 1
    assert index[-1] == 31
    # a test array is cut into 32 equal strips
    assert [c.stop - c.start for c in constants.amp_columns(64)] == [2] * 32


def test_jwst_bit_values_match_the_package():
    from jwst.datamodels import dqflags

    for name, value in constants.JWST_DQ.items():
        assert dqflags.pixel[name] == value, name


def test_dq_remap_to_the_jwst_convention():
    j = constants.JWST_DQ
    roman = {name: np.uint32(1 << bit) for bit, name in constants.ROMAN_DQ.items()}
    dq = np.array([0,
                   roman['DO_NOT_USE'] | roman['SATURATED'],
                   roman['GW_AFFECTED_DATA'],     # bit 4: JWST's OUTLIER
                   roman['OUTLIER'],              # bit 7: JWST's CHARGELOSS
                   roman['UNRELIABLE_ERROR'],     # no JWST counterpart
                   roman['UNRELIABLE_RESET'],
                   roman['REFERENCE_PIXEL'] | roman['HOT']], dtype=np.uint32)
    out = constants.to_jwst_dq(dq)
    assert out.dtype == np.uint32
    assert list(out) == [0, j['DO_NOT_USE'] | j['SATURATED'], j['JUMP_DET'],
                         j['OUTLIER'], j['OTHER_BAD_PIXEL'],
                         j['OTHER_BAD_PIXEL'],
                         j['REFERENCE_PIXEL'] | j['HOT']]
    # every flag the two conventions share keeps its bit
    for bit, name in constants.ROMAN_DQ.items():
        if name in j and name not in ('OUTLIER',):
            assert constants.to_jwst_dq(np.uint32(1 << bit)) == 1 << bit, name


# --- field table and config ----------------------------------------------------

FIELDS_TOML = """
config_version = 2

[deep.nircam]
filters = ["f444w"]
files = ["jw01180*"]

[deep.romanwfi]
filters = ["f087", "f158"]
files = ["r0034201001001001001*"]
skip = ["r0034201001001001001_0003_wfi13*"]

[roman_only.romanwfi]
filters = "f087"
files = "r00342*"

[deep.tiling.main]
tangent_point = [10.01, -45.28]

[deep.romanwfi.outlier]
snr = "4.0 3.0"

[deep.romanwfi.align]
enabled = true
absolute = "deep_gaia.ecsv"

[roman_only.tiling.main]
tangent_point = [10.0, 2.0]

[deep.tiling.main.tiles.t1.55mas]
crpix = [500.5, 500.5]
naxis = [1000, 1000]
"""


@pytest.fixture
def fields_file(tmp_path):
    p = tmp_path / 'fields.toml'
    p.write_text(FIELDS_TOML)
    return str(p)


def test_roman_field_reads_its_sub_table(fields_file):
    f = RomanField.load('deep', fields_file)
    assert f.instrument == 'romanwfi'
    assert f.filters == ['f087', 'f158']
    assert f.files == ['r0034201001001001001*']
    assert f.skip == ['r0034201001001001001_0003_wfi13*']
    assert f.step_overrides['outlier'] == {'snr': '4.0 3.0'}
    assert f.tangent_point == (10.01, -45.28)
    assert list(f.tiles) == ['t1']


def test_a_roman_field_cannot_override_the_shared_process_steps(tmp_path):
    p = tmp_path / 'f.toml'
    base = ('config_version = 2\n[x.tiling.main]\ntangent_point = [1, 2]\n[x.romanwfi]\nfilters = ["f087"]\n'
            'files = ["r00342*"]\n')
    p.write_text(base + '[x.romanwfi.bkg]\nn_iterations = 3\n')
    with pytest.raises(ValueError, match=r'every field shares'):
        RomanField.load('x', str(p))
    p.write_text(base.replace('[x]', '[exposures]').replace('[x.', '[exposures.'))
    with pytest.raises(ValueError, match=r'shared exposures'):
        RomanField.load('exposures', str(p))


def test_a_bare_glob_is_limited_by_the_region_or_the_tiles(tmp_path):
    p = tmp_path / 'f.toml'
    p.write_text('config_version = 2\n[x.tiling.main]\ntangent_point = [1, 2]\n[x.romanwfi]\nfilters = ["f087"]\n'
                 'files = ["*"]\n')
    with pytest.raises(ValueError, match=r'region.\) or tiles'):
        RomanField.load('x', str(p))
    p.write_text('config_version = 2\n[x.tiling.main]\ntangent_point = [1, 2]\n[x.romanwfi]\nfilters = ["f087"]\n'
                 'files = ["*"]\n[x.tiling.main.tiles.t1.55mas]\ncrpix = [50.5, 50.5]\n'
                 'naxis = [100, 100]\n')
    f = RomanField.load('x', str(p))
    assert len(f.membership_areas()) == 1             # the tile


def test_nircam_field_ignores_the_roman_table(fields_file):
    f = Field.load('deep', fields_file)
    assert f.instrument == 'nircam' and f.filters == ['f444w']
    assert list(f.tiles) == ['t1']          # `romanwfi` is not a tile
    assert f.step_overrides == {}


def test_roman_only_field_and_missing_table(fields_file, tmp_path):
    f = RomanField.load('roman_only', fields_file)
    assert f.filters == ['f087'] and f.files == ['r00342*']
    with pytest.raises(ValueError, match=r'\[roman_only\.nircam\]'):
        Field.load('roman_only', fields_file)
    p = tmp_path / 'other.toml'
    p.write_text('config_version = 2\n[x.tiling.main]\ntangent_point = [1, 2]\n[x.nircam]\nfilters = ["f444w"]\n'
                 'files = ["jw01180*"]\n')
    with pytest.raises(ValueError, match=r'\[x\.romanwfi\]'):
        RomanField.load('x', str(p))


def test_a_jwst_glob_is_refused(tmp_path):
    p = tmp_path / 'bad.toml'
    p.write_text('config_version = 2\n[x.tiling.main]\ntangent_point = [1, 2]\n[x.romanwfi]\n'
                 'filters = ["f087"]\nfiles = ["jw01180*"]\n')
    with pytest.raises(ValueError):
        RomanField.load('x', str(p))


def test_workspace_and_raw_files(fields_file, tmp_path, monkeypatch):
    f = RomanField.load('deep', fields_file)
    root = str(tmp_path / 'root')
    f.setup_workspace(root)
    assert f.raw_root == f'{root}/raw/romanwfi'
    assert f.filter_dir('f087') == f'{root}/products/romanwfi/deep/f087'
    assert f.filter_dir('f087', work=True) == (
        f'{root}/products/romanwfi_work/deep/f087')
    assert f.mask_dir == f'{root}/reference/romanwfi/deep/masks'
    # one reference catalog per field, shared with NIRCam and MIRI
    assert f.refcat_dir == f'{root}/reference/nircam/deep/astrom_cats'

    raw = os.path.join(root, 'raw', 'romanwfi', '342', 'f087')
    os.makedirs(raw)
    names = [f'{VISIT}_0001_wfi12_f087_cal.asdf',
             f'{VISIT}_0003_wfi13_f087_cal.asdf',      # on the skip list
             f'{VISIT}_0001_wfi12_f087_wcs.asdf',      # not a Level 2 image
             'r0034201001001001002_0001_wfi12_f087_cal.asdf']   # another visit
    for name in names:
        open(os.path.join(raw, name), 'w').close()
    _fake_l2_reader(monkeypatch)
    assert [os.path.basename(p) for p in f.get_l2_files('f087')] == names[:1]


def test_step_config_routing(fields_file):
    f = RomanField.load('deep', fields_file)
    cfg = load_config()
    b = get_step_config('bkg', cfg, f)
    assert b['n_iterations'] == 2
    assert b['striping']['rows'] is True             # the Roman default
    o = get_step_config('outlier', cfg, f)
    assert o['snr'] == '4.0 3.0'                     # the field's override
    assert o['scope'] == 'block'                     # the Roman default
    a = get_step_config('align', cfg, f)
    assert a['enabled'] is True and a['absolute'] == 'deep_gaia.ecsv'
    assert a['tie']['detector_shift'] == 'all'       # [romanwfi.align.tie]
    d = get_step_config('detect', cfg, f)
    assert d['minarea'] == 5 and d['fwhm_by_filter']['f158'] == 1.6
    r = get_step_config('resample', cfg, f)
    assert r['pixel_scale'] == '60mas'                # nests in NIRCam's 30 mas
    assert 'romanwfi' in r['mosaic_name']


def test_align_is_on_unless_the_field_disables_it(fields_file, tmp_path):
    from campfire_pipeline.roman import orchestrate

    cfg = load_config()
    assert cfg['romanwfi']['align']['method'] == 'detector'
    assert orchestrate.align_enabled(RomanField.load('deep', fields_file), cfg)
    assert orchestrate.align_enabled(
        RomanField.load('roman_only', fields_file), cfg)
    off = tmp_path / 'off.toml'
    off.write_text('config_version = 2\n[plain.tiling.main]\ntangent_point = [10.0, -45.0]\n'
                   '[plain.romanwfi]\nfilters = ["f087"]\nfiles = ["r00342*"]\n'
                   '[plain.romanwfi.align]\nenabled = false\n')
    assert not orchestrate.align_enabled(RomanField.load('plain', str(off)), cfg)


def test_keyset_order_and_stamp(tmp_path):
    keys = cfp.ROMANWFI.keys
    assert keys[:4] == ['CFP_ING', 'CFP_BKG', 'CFP_SRC', 'CFP_PREV']
    assert keys.index('CFP_ALGN') < keys.index('CFP_OUT')
    assert set(keys) <= set(cfp.ROMANWFI.comments)
    card = cfp.format(keyset=cfp.ROMANWFI, CFP_ING='photmjsr=0.82')['CFP_ING']
    assert card[0] == 'photmjsr=0.82'
    # the whole card fits in 80 characters: astropy would truncate the comment
    assert len(str(fits.Card('CFP_ING', 'photmjsr=0.82039 var_rnoise=derived',
                             card[1]))) == 80
    with pytest.raises(Exception):
        cfp.format(CFP_ING='x')                      # not a NIRCam key


# --- the canonical file and the adapter seam ----------------------------------

def test_canonical_round_trip(tmp_path):
    rng = np.random.default_rng(0)
    sci = rng.normal(0.2, 0.02, (96, 96)).astype(np.float32)
    path = write_exposure(tmp_path, 1, 'wfi12', sci)

    with fits.open(path) as hdul:
        assert [h.name for h in hdul] == ['PRIMARY', 'SCI', 'ERR', 'DQ',
                                          'VAR_POISSON', 'VAR_RNOISE', 'GWCS']
        assert hdul[0].header['CFINSTR'] == 'romanwfi'
        assert hdul['SCI'].header['CTYPE1'].startswith('RA---TAN')
        assert hdul['SCI'].header['S_REGION'].startswith('POLYGON ICRS ')
        assert hdul['DQ'].data.dtype.kind == 'u'

    with rx.Model(path) as model:
        assert model.shape == (96, 96)
        assert model.data.dtype.isnative and model.dq.dtype.isnative
        np.testing.assert_array_equal(model.data, sci)
        assert model.meta.instrument.filter == 'F087'
        assert model.meta.photometry.conversion_megajanskys == 0.82
        ra, dec = model.meta.wcs(48.0, 48.0)
        assert (ra, dec) == pytest.approx((10.0, -45.0), abs=1e-9)
        # the FITS approximation agrees with the gwcs
        from astropy.wcs import WCS
        fra, fdec = WCS(model.sci_header).all_pix2world(10.0, 80.0, 0)
        gra, gdec = model.meta.wcs(10.0, 80.0)
        assert (float(fra), float(fdec)) == pytest.approx((gra, gdec), abs=1e-7)
        np.testing.assert_array_equal(model.var_flat, 0)   # absent: zeros


def test_model_save_keeps_extensions_and_writes_a_new_wcs(tmp_path):
    from campfire_pipeline.common.io import atomic_save

    path = write_exposure(tmp_path, 1, 'wfi12', np.ones((96, 96)))
    with rx.Model(path) as model:
        model.data = model.data * 2
        model.dq = model.dq | np.uint32(1)
        atomic_save(model, path,
                    header_updates=cfp.format(keyset=cfp.ROMANWFI,
                                              CFP_BKG='level=1'),
                    extra_hdus=[fits.ImageHDU(np.ones((96, 96), 'uint8'),
                                              name='SRCMASK')])
    assert cfp.has_step(path, 'CFP_BKG', keyset=cfp.ROMANWFI)

    shifted = tan_gwcs(ra=10.001, shape=(96, 96))
    with rx.Model(path) as model:
        assert model.data[0, 0] == 2 and model.dq[0, 0] == 1
        old_region = model.sci_header['S_REGION']
        model.meta.wcs = shifted
        rx.update_fits_wcsinfo(model)
        assert model.meta.wcsinfo.s_region != old_region
        atomic_save(model, path)
    with fits.open(path) as hdul:
        assert 'SRCMASK' in hdul                       # carried through
        assert hdul[0].header['CFP_BKG'] == 'level=1'
        from astropy.wcs import WCS
        ra, _ = WCS(hdul['SCI'].header).all_pix2world(48.0, 48.0, 0)
        assert float(ra) == pytest.approx(10.001, abs=1e-7)
    assert rx.read_wcs(path)(48.0, 48.0)[0] == pytest.approx(10.001, abs=1e-9)


def test_adapter_dispatch_leaves_jwst_files_alone(tmp_path):
    roman = write_exposure(tmp_path, 1, 'wfi12', np.ones((96, 96)))
    jwst_like = str(tmp_path / 'jw01727001001_02101_00001_nrca1.fits')
    fits.PrimaryHDU().writeto(jwst_like)

    assert seam.adapter_for(roman) is rx
    assert seam.adapter_for(jwst_like) is None
    assert seam.open_chips([jwst_like]) is None
    assert seam.open_chips([]) is None

    Model, update = seam.model_io(roman)
    assert Model is rx.Model and update is rx.update_fits_wcsinfo
    from jwst.assign_wcs.util import update_fits_wcsinfo
    from jwst.datamodels import ImageModel
    assert seam.model_io(jwst_like) == (ImageModel, update_fits_wcsinfo)

    chip, = seam.open_chips([roman])
    assert seam.is_chip(chip) and not seam.is_chip(object())
    assert (chip.key, chip.exposure_id, chip.visit, chip.detector) == (
        f'{VISIT}_0001_wfi12', f'{VISIT}_0001', VISIT, 'wfi12')
    assert chip.filter == 'f087' and chip.shape == (96, 96)
    assert chip.pixel_area_arcsec2 == pytest.approx(0.0121, rel=1e-6)


def test_chip_good_pixels_follow_good_bits(tmp_path):
    j = constants.JWST_DQ
    dq = np.zeros((96, 96), np.uint32)
    dq[0, 0] = j['DO_NOT_USE']
    dq[0, 1] = j['SATURATED']
    dq[0, 2] = j['JUMP_DET']
    path = write_exposure(tmp_path, 1, 'wfi12', np.ones((96, 96)), dq=dq)
    good = seam.open_chips([path])[0].load().good
    assert not good[0, 0] and good[0, 1] and good[0, 2] and good[5, 5]
    strict = seam.open_chips([path], good_bits='JUMP_DET')[0].load().good
    assert not strict[0, 0] and not strict[0, 1] and strict[0, 2]


# --- drizzle and the outlier pass on chips ------------------------------------

def _dithered_chips(directory, n=3, sigma=0.02, seed=3):
    """*n* exposures of one detector, dithered by a few pixels, of a flat sky
    with one star; returns their paths."""
    rng = np.random.default_rng(seed)
    yy, xx = np.mgrid[:96, :96]
    paths = []
    for i in range(n):
        crpix = (48.0 + 2.3 * i, 48.0 - 1.7 * i)
        star = 5.0 * np.exp(-0.5 * ((xx - crpix[0] - 10) ** 2
                                    + (yy - crpix[1] + 6) ** 2) / 1.2 ** 2)
        sci = 1.0 + star + rng.normal(0, sigma, (96, 96))
        paths.append(write_exposure(directory, i + 1, 'wfi12', sci, sigma=sigma,
                                    wcs=tan_gwcs(crpix=crpix, shape=(96, 96))))
    return paths


def test_chips_drizzle_onto_a_tile(tmp_path):
    from campfire_pipeline.nircam.drizzle import drizzle_tile

    paths = _dithered_chips(tmp_path)
    out = str(tmp_path / 'mosaic_i2d.fits')
    drizzle_tile(paths, out, crpix=(99.5, 99.5), crval=(10.0, -45.0),
                 shape=(200, 200), rotation=0.0, pixel_scale=0.055)
    with fits.open(out) as hdul:
        names = {h.name for h in hdul}
        assert {'SCI', 'ERR', 'WHT'} <= names
        sci, err, wht = (hdul[n].data for n in ('SCI', 'ERR', 'WHT'))
        header = hdul['SCI'].header
        assert hdul[0].header['TELESCOP'] == 'ROMAN'
    inner = np.zeros(sci.shape, bool)
    inner[30:170, 30:170] = True
    # surface brightness is conserved; the star sits at its sky position
    star = np.hypot(*(np.indices(sci.shape) - np.array([87.5, 119.5])[:, None, None])) < 12
    assert np.median(sci[inner & ~star]) == pytest.approx(1.0, abs=0.01)
    peak = np.unravel_index(np.argmax(np.where(inner, sci, 0)), sci.shape)
    assert peak == pytest.approx((87.5, 119.5), abs=1.5)
    assert header['CRVAL1'] == pytest.approx(10.0)
    # three inputs of sigma 0.02 at half the pixel scale: correlated, so the
    # per-pixel error lies between the uncorrelated mean and a single input's
    assert 0.02 / np.sqrt(3) * 0.9 < np.median(err[inner]) < 0.02 * 2.1
    assert np.all(wht[inner] > 0)


def test_outlier_pass_flags_a_cosmic_ray_and_spares_the_star(tmp_path):
    from campfire_pipeline.imaging import flags
    from campfire_pipeline.imaging.outlier import flag_visit_chips

    paths = _dithered_chips(tmp_path, n=4)
    with fits.open(paths[1], mode='update') as hdul:
        hdul['SCI'].data[40:42, 60:63] += 3.0             # 150 sigma
    flags_dir = str(tmp_path / 'work')
    for p in paths:
        flags.ensure(flags_dir, p)
    chips = seam.open_chips(paths, flags_dir=flags_dir)
    counts = flag_visit_chips(chips, paths, flags_dir, snr=(5.0, 4.0),
                              scale=(1.2, 0.7))
    assert set(counts) == set(paths)
    hit = flags.read_plane(flags_dir, paths[1], 'OUT') != 0
    assert hit[40:42, 60:63].all()
    assert hit.sum() < 40                                  # the hit and its rim
    for p in (paths[0], paths[2], paths[3]):
        assert (flags.read_plane(flags_dir, p, 'OUT') != 0).mean() < 2e-3
    assert flags.has_step(flags_dir, paths[1], 'CFP_OUT')
    # the flags reach the next read of the chip
    again = seam.open_chips(paths, flags_dir=flags_dir)[1].load().good
    assert not again[40, 61] and again[10, 10]



@pytest.mark.parametrize('processes', [1, 2])
def test_one_pass_flags_as_the_visit_pass_does(tmp_path, processes):
    from campfire_pipeline.imaging import flags
    from campfire_pipeline.imaging.outlier import (flag_chips_once,
                                                   flag_visit_chips)

    paths = _dithered_chips(tmp_path, n=4)
    with fits.open(paths[1], mode='update') as hdul:
        hdul['SCI'].data[40:42, 60:63] += 3.0             # 150 sigma
    planes = {}
    for scope in ('visit', 'once'):
        flags_dir = str(tmp_path / scope)
        for p in paths:
            flags.ensure(flags_dir, p)
        chips = seam.open_chips(paths, flags_dir=flags_dir)
        if scope == 'visit':
            flag_visit_chips(chips, paths, flags_dir, snr=(5.0, 4.0),
                             scale=(1.2, 0.7))
        else:
            # two of the four flagged: the other two are only compared with
            counts = flag_chips_once(chips, paths[:2], flags_dir,
                                     snr=(5.0, 4.0), scale=(1.2, 0.7),
                                     processes=processes)
            assert set(counts) == set(paths[:2])
            assert not flags.has_step(flags_dir, paths[2], 'CFP_OUT')
            assert not [n for n in os.listdir(flags_dir)
                        if n.startswith('.outlier_')]     # scratch removed
        planes[scope] = [flags.read_plane(flags_dir, p, 'OUT') != 0
                         for p in paths[:2]]
    hit = planes['once'][1]
    assert hit[40:42, 60:63].all() and hit.sum() < 40
    assert planes['once'][0].mean() < 2e-3
    # the same grid here (one detector), so the same flags
    for a, b in zip(planes['visit'], planes['once']):
        assert np.array_equal(a, b)


def test_filter_scope_flags_once_and_then_skips(tmp_path):
    from campfire_pipeline.imaging import flags
    from campfire_pipeline.nircam.steps.outlier import outlier_filter_campfire

    (tmp_path / 'f158').mkdir()
    paths = _dithered_chips(tmp_path / 'f158', n=4)
    work, prod = tmp_path / 'work', tmp_path / 'prod'

    class _Field:
        name = 'f'

        def filter_dir(self, filtname, work=False):
            return str(tmp_path / ('work' if work else 'prod'))

    prod.mkdir()
    for p in paths:
        flags.ensure(str(work), p)
    chips = seam.open_chips(paths)
    sregions = []
    for c in chips:
        ra, dec = c.pixel_to_world(np.array([0, 95, 95, 0.]), np.array([0, 0, 95, 95.]))
        sregions.append('POLYGON ICRS ' + ' '.join(
            f'{a} {d}' for a, d in zip(np.asarray(ra), np.asarray(dec))))
    visits = {'v1': paths[:2], 'v2': paths[2:]}
    cfg = {'scope': 'filter', 'snr': '5.0 4.0', 'scale': '1.2 0.7'}
    outlier_filter_campfire(visits, paths, sregions, _Field(), cfg)
    assert all(flags.has_step(str(work), p, 'CFP_OUT') for p in paths)
    assert sorted(os.listdir(prod)) == ['outlier_v1_manifest.json',
                                        'outlier_v2_manifest.json']
    stamps = [flags.read_header(str(work), p)['CFP_OUT'] for p in paths]
    outlier_filter_campfire(visits, paths, sregions, _Field(), cfg)  # up to date
    assert [flags.read_header(str(work), p)['CFP_OUT'] for p in paths] == stamps


def test_filter_scope_needs_chip_inputs(tmp_path):
    from campfire_pipeline.nircam.steps.outlier import outlier_filter_campfire

    class _Field:
        name = 'f'

        def filter_dir(self, filtname, work=False):
            return str(tmp_path / ('work' if work else 'prod'))

    files = [str(tmp_path / 'f444w' / 'jw01234001001_02101_00001_nrcalong_cal.fits')]
    sreg = ['POLYGON ICRS 10 10 10.1 10 10.1 10.1 10 10.1']
    with pytest.raises(ValueError, match='scope = "filter"'):
        outlier_filter_campfire({'v1': files}, files, sreg, _Field(),
                                {'scope': 'filter'}, overwrite=True)


# --- readout pattern and the bkg step -----------------------------------------

def _pattern_frame(n=512, seed=5):
    """Sky + a row pattern common to the amplifiers + column levels +
    amplifier offsets + white noise + compact sources; returns
    ``(frame, row, column, pedestal, sources)``."""
    rng = np.random.default_rng(seed)
    row = np.cumsum(rng.normal(0, 0.002, n))
    row -= np.median(row)
    column = rng.normal(0, 0.003, n)
    pedestal = np.zeros(n)
    for cols in constants.amp_columns(n):
        column[cols] -= np.median(column[cols])
        pedestal[cols] = rng.normal(0, 0.005)
    sources = np.zeros((n, n), bool)
    for _ in range(n // 16):
        cy, cx = rng.integers(8, n - 8, 2)
        sources[cy - 2:cy + 3, cx - 2:cx + 3] = True
    frame = (0.2 + row[:, None] + column[None, :] + pedestal[None, :]
             + rng.normal(0, 0.02, (n, n)) + 2.0 * sources)
    return frame, row, column, pedestal, sources


def test_striping_separates_rows_and_columns():
    frame, row, column, pedestal, sources = _pattern_frame()
    data = frame - 0.2 - pedestal[None, :]
    vcol, h = readout.striping(data, sources)
    white = 1.2533 * 0.02 / np.sqrt(512)                 # error of a median
    assert np.std(vcol[0] - column) < 1.5 * white
    assert np.std(h[:, 0] - row) < 1.5 * white
    assert np.median(h[:, 0]) == pytest.approx(0, abs=1e-12)
    # each amplifier's columns have zero median: its level is the pedestal's
    for cols in constants.amp_columns(512):
        assert np.median(vcol[0, cols]) == pytest.approx(0, abs=1e-12)
    # terms can be switched off
    vcol0, h0 = readout.striping(data, sources, columns=False, rows=False)
    assert np.all(vcol0 == 0) and np.all(h0 == 0)


def test_rows_and_columns_with_too_few_pixels():
    frame, row, column, pedestal, sources = _pattern_frame()
    data = frame - 0.2 - pedestal[None, :] - column[None, :]
    mask = sources.copy()
    mask[100:103, 60:] = True          # three rows nearly all masked
    mask[40:, 200] = True              # one column nearly all masked
    h = readout.row_term(data, mask, min_pixels=400)[:, 0]
    assert np.all(np.isfinite(h))
    # interpolated from the neighbouring rows, not measured on 60 pixels
    assert h[101] == pytest.approx(np.interp(101, [99, 103], [h[99], h[103]]))
    vcol = readout.column_term(data + column[None, :], mask, min_pixels=200)
    assert vcol[0, 200] == 0


def test_per_amplifier_row_term():
    rng = np.random.default_rng(2)
    n = 1024
    cols = constants.amp_columns(n)
    drift = np.zeros((n, n))
    t = np.linspace(0, 4 * np.pi, n)
    for i, c in enumerate(cols):
        drift[:, c] = (0.004 * np.sin(t + i))[:, None]
    data = drift + rng.normal(0, 0.02, (n, n))
    term = readout.amp_row_term(data, np.zeros((n, n), bool), smooth=33)
    assert np.std(term - drift) < 0.3 * np.std(drift)
    _, h = readout.striping(data, np.zeros((n, n), bool), per_amp=True,
                            amp_smooth=33)
    # with the common row term on top, whose noise is a row median's
    assert np.std(h - drift) < 0.5 * np.std(drift)


def _bkg_config(**over):
    cfg = dict(load_config()['romanwfi']['bkg'])
    cfg.update(over)
    return cfg


def test_reduce_frame_recovers_sky_and_pattern():
    frame, row, column, pedestal, sources = _pattern_frame(n=512)
    truth = 0.2 + row[:, None] + column[None, :] + pedestal[None, :]
    err = np.full(frame.shape, 0.02, np.float32)
    dq = np.zeros(frame.shape, np.uint32)
    dq[:3] = constants.JWST_DQ['DO_NOT_USE']
    comp = {}
    correction, srcmask, good, resid, level = bkg.reduce_frame(
        frame.astype(np.float32), err, dq, _bkg_config(), components_out=comp)
    assert not good[:3].any() and good[3:].all()
    assert srcmask[sources & good].mean() > 0.95
    assert level == pytest.approx(0.2, abs=0.005)
    d = (correction - truth)[good]
    assert abs(np.median(d)) < 0.002
    # what is left of the pattern is at the level white noise allows
    left = np.where(good, correction - truth, np.nan)
    white = 1.2533 * 0.02 / np.sqrt(512)
    assert np.nanstd(np.nanmedian(left, axis=1)) < 2.5 * white
    assert np.nanstd(np.nanmedian(left, axis=0)) < 2.5 * white
    assert {'ped', 'vcol', 'h', 'b2d'} <= set(comp)
    assert np.std(resid[good & ~srcmask]) == pytest.approx(0.02, rel=0.1)

    # without the readout terms the pattern stays in the frame
    off = _bkg_config(striping={'rows': False, 'columns': False})
    c2 = bkg.reduce_frame(frame.astype(np.float32), err, dq, off)[0]
    left2 = np.where(good, c2 - truth, np.nan)
    assert np.nanstd(np.nanmedian(left2, axis=1)) > 5 * white


def test_background_variance_comes_from_the_smooth_model():
    rng = np.random.default_rng(9)
    k, sky_level, read = 1.5e-3, 0.17, 3e-5
    noise = rng.normal(0, 0.017, 20000)
    sci = sky_level + noise
    sci[:100] += 5.0                                  # sources
    var_poisson = k * np.clip(sci, 0, None)           # as the Level 2 has it
    sky = np.ones(sci.shape, bool)
    sky[:100] = False
    coefficient = bkg.poisson_coefficient(sci, var_poisson, sky)
    assert coefficient == pytest.approx(k, rel=1e-3)
    correction = np.full(sci.shape, sky_level)
    var_bg, var_src = bkg.split_background_variance(
        correction, np.full(sci.shape, read), var_poisson, coefficient)
    # one value on blank sky: a weight that does not follow the pixel's noise
    np.testing.assert_allclose(var_bg, read + k * sky_level, rtol=1e-3)
    # the source's Poisson noise stays in the other term
    np.testing.assert_allclose(var_src[:100], k * (sci[:100] - sky_level),
                               rtol=1e-2)
    assert np.all(var_src >= 0)
    # nothing to measure it on
    assert bkg.poisson_coefficient(sci, np.zeros_like(sci), sky) == 0.0
    vb, vs = bkg.split_background_variance(correction, read, var_poisson, 0.0)
    np.testing.assert_allclose(vb, read)
    np.testing.assert_allclose(vs, var_poisson)


def test_bkg_step_writes_the_background_limited_variance(tmp_path):
    n = 1024
    frame, row, column, pedestal, sources = _pattern_frame(n=n)
    path = write_exposure(tmp_path, 1, 'wfi12', frame, sigma=0.02,
                          wcs=tan_gwcs(shape=(n, n)))
    # a Level 2 split: read noise a tenth of the sky's variance, the rest
    # Poisson and proportional to the pixel's signal
    k = 0.9 * 0.02 ** 2 / 0.2
    with fits.open(path, mode='update') as hdul:
        hdul['VAR_RNOISE'].data[:] = 0.1 * 0.02 ** 2
        hdul['VAR_POISSON'].data[:] = k * np.clip(hdul['SCI'].data, 0, None)
        hdul['ERR'].data[:] = np.sqrt(hdul['VAR_RNOISE'].data
                                      + hdul['VAR_POISSON'].data)
    f = type('F', (), {'name': 'deep'})()
    bkg.bkg_step(path, f, _bkg_config())
    assert cfp.has_step(path, 'CFP_BKG', keyset=cfp.ROMANWFI)
    with fits.open(path) as hdul:
        assert 'SRCMASK' in hdul
        sci = hdul['SCI'].data
        src = hdul['SRCMASK'].data.astype(bool)
        vr, vp, err = (hdul[k].data for k in ('VAR_RNOISE', 'VAR_POISSON', 'ERR'))
        assert hdul[0].header['VARRSRC'] == 'background'
        assert hdul['SCI'].header['BKGLEVEL'] == pytest.approx(0.2, abs=0.005)
    sky = ~src
    assert np.median(sci[sky]) == pytest.approx(0, abs=0.002)
    # on blank sky VAR_RNOISE is the whole variance, matches the scatter, and
    # does not follow the pixel's own noise
    assert np.median(vr[sky]) == pytest.approx(np.var(sci[sky]), rel=0.2)
    assert abs(np.corrcoef(vr[sky], sci[sky])[0, 1]) < 0.05
    assert np.median(vp[sky]) < 0.1 * np.median(vr[sky])
    # on a source the source's Poisson noise is in VAR_POISSON
    core = sources & (sci > 1.0)
    assert np.median(vp[core]) > 5 * np.median(vr[core])
    np.testing.assert_allclose(err ** 2, vr + vp, rtol=1e-4)
    # a second call is a no-op
    before = os.path.getmtime(path)
    bkg.bkg_step(path, f, _bkg_config())
    assert os.path.getmtime(path) == before



def test_bkg_detects_the_sources_in_the_same_write(tmp_path):
    from campfire_pipeline.roman.steps import detect
    n = 512
    frame, row, column, pedestal, sources = _pattern_frame(n=n)
    wcs = tan_gwcs(shape=(n, n))
    path = write_exposure(tmp_path, 1, 'wfi12', frame, sigma=0.02, wcs=wcs)
    with fits.open(path, mode='update') as hdul:
        hdul[0].header['FILTER'] = 'F087'
    from campfire_pipeline.roman import sources as sources_mod
    from test_roman_tie import _field
    f = _field(tmp_path)
    cfg = load_config()['romanwfi']['detect']
    bkg.bkg_step(path, f, _bkg_config(), detect_config=cfg)
    with fits.open(path) as hdul:
        hdr, cat = hdul[0].header, hdul['ALGNCAT'].data
    # the detections are also in a file of their own, off scratch
    kept = sources_mod.path_of(f, path, 'f087')
    with fits.open(kept) as hdul:
        np.testing.assert_array_equal(hdul['ALGNCAT'].data['ra'], cat['ra'])
        assert hdul[0].header['SRCFP'] == hdr['SRCFP']
    stamp = os.stat(kept).st_mtime_ns
    assert sources_mod.sync(f, path) == kept          # unchanged: not written
    assert os.stat(kept).st_mtime_ns == stamp
    assert cfp.step_value(hdr, 'CFP_SRC', keyset=cfp.ROMANWFI)
    assert hdr['SRCFP'] == detect.fingerprint(detect.settings(cfg, 'f087'))
    assert len(cat) > 0
    # sky positions under the exposure's own WCS
    ra, dec = wcs(cat['x'], cat['y'])
    np.testing.assert_allclose(cat['ra'], ra, atol=1e-9)
    np.testing.assert_allclose(cat['dec'], dec, atol=1e-9)
    assert detect.current(hdr, cfg)
    assert not detect.current(hdr, dict(cfg, minarea=9))
    # other settings: detect on its own, on the same pixels
    with fits.open(path) as hdul:
        sci = hdul['SCI'].data.copy()
    detect.detect_step(path, f, dict(cfg, minarea=9))
    with fits.open(path) as hdul:
        assert detect.current(hdul[0].header, dict(cfg, minarea=9))
        np.testing.assert_array_equal(hdul['SCI'].data, sci)
        assert cfp.has_step(path, 'CFP_BKG', keyset=cfp.ROMANWFI)
    assert fits.getheader(kept)['SRCFP'] != hdr['SRCFP']

# --- ingest -------------------------------------------------------------------

def test_split_variance():
    rng = np.random.default_rng(4)
    vp = rng.uniform(1.0, 2.0, (50, 50)).astype(np.float16)
    vr_true = 0.25
    err = np.sqrt(vp.astype(np.float32) + vr_true).astype(np.float16)
    err[0, 0] = np.sqrt(vp[0, 0]) * 0.9          # err^2 < var_poisson
    err[0, 1] = np.nan
    vr, level = ingest.split_variance(err, vp)
    assert level == pytest.approx(vr_true, rel=0.02)
    assert vr[0, 0] == pytest.approx(level) and vr[0, 1] == pytest.approx(level)
    assert vr.min() >= 0.5 * level
    assert np.median(vr) == pytest.approx(vr_true, rel=0.02)
    with pytest.raises(ValueError):
        ingest.split_variance(np.zeros((4, 4), np.float16),
                              np.ones((4, 4), np.float16))


def _write_level2(path, *, with_rnoise=False, file_date=None):
    """A Level 2 file as a plain ASDF tree (what ``asdf`` hands back without
    ``roman_datamodels``)."""
    import asdf

    rng = np.random.default_rng(6)
    n = 64
    data = rng.normal(0.25, 0.02, (n, n)).astype(np.float32)
    data[3, 4] = np.nan
    vp = np.full((n, n), 3e-4, np.float16)
    err = np.sqrt(vp.astype(np.float32) + 1e-4).astype(np.float16)
    dq = np.zeros((n, n), np.uint32)
    dq[0, 0] = 1 << 4                  # Roman GW_AFFECTED_DATA
    t0 = Time('2027-01-01T00:00:00', scale='utc')
    tree = {'roman': {
        'data': data, 'err': err, 'var_poisson': vp, 'dq': dq,
        'meta': {
            'calibration_software_version': '0.22.0',
            'photometry': {'conversion_megajanskys': 0.8, 'pixel_area': PIXAR_SR},
            'wcs': tan_gwcs(shape=(n, n), crpix=(32.0, 32.0)),
            'wcsinfo': {'v2_ref': 100.0, 'v3_ref': -200.0, 'roll_ref': 30.0,
                        'ra_ref': 10.0, 'dec_ref': -45.0, 'v3yangle': -60.0,
                        'vparity': -1},
            'exposure': {'start_time': t0, 'mid_time': t0 + 147 * u.s,
                         'end_time': t0 + 294 * u.s, 'exposure_time': 294.0,
                         'effective_exposure_time': 290.0, 'nresultants': 8,
                         'ma_table_number': 1005, 'type': 'WFI_IMAGE'},
            'observation': {'program': 342, 'visit_id': VISIT[1:],
                            'exposure': 2},
            'instrument': {'detector': 'WFI11', 'optical_element': 'F087'},
            'cal_step': {'tweakreg': 'COMPLETE'},
            'ref_file': {'crds': {'context': 'roman_0061.pmap'}},
            'velocity_aberration': {'scale_factor': 1.00002},
        }}}
    if with_rnoise:
        tree['roman']['var_rnoise'] = np.full((n, n), 2e-4, np.float16)
    if file_date is not None:
        tree['roman']['meta']['file_date'] = Time(file_date, scale='utc')
    asdf.AsdfFile(tree).write_to(path)
    return data, err, vp


def test_ingest_takes_the_mid_time_halfway_when_the_level2_has_none(tmp_path):
    import asdf
    l2 = str(tmp_path / f'{VISIT}_0002_wfi11_f087_cal.asdf')
    _write_level2(l2)
    with asdf.open(l2, mode='rw') as af:
        del af['roman']['meta']['exposure']['mid_time']
        af.update()
    out = str(tmp_path / rx.canonical_name(l2))
    ingest.convert(l2, out, reduction_version='abc1234')
    p = fits.getheader(out)
    assert p['EXPMID'] == pytest.approx((p['EXPSTART'] + p['EXPEND']) / 2, abs=1e-8)


def test_a_mosaic_carries_the_fits_time_cards(tmp_path):
    a = write_exposure(tmp_path, 1, 'wfi01', np.ones((8, 8)))
    b = write_exposure(tmp_path, 2, 'wfi01', np.ones((8, 8)))
    with fits.open(b, mode='update') as hdul:     # one ingested without EXPMID
        h = hdul[0].header
        del h['EXPMID']
        h['EXPSTART'], h['EXPEND'] = 61001.0, 61001.004
    chips = [rx.open_chip(a), rx.open_chip(b)]
    assert chips[1].mid_mjd == pytest.approx(61001.002)
    _, sci = rx.RomanChip.mosaic_header(chips)
    cards = {k: v for k, v, _ in sci}
    assert cards['MJD-BEG'] == 61000.0 and cards['MJD-END'] == 61001.004
    assert cards['MJD-AVG'] == pytest.approx((61000.002 + 61001.002) / 2)


def test_ingest_converts_a_level2_file(tmp_path):
    l2 = str(tmp_path / f'{VISIT}_0002_wfi11_f087_cal.asdf')
    data, err, vp = _write_level2(l2)
    out = str(tmp_path / rx.canonical_name(l2))
    summary = ingest.convert(l2, out, reduction_version='abc1234')
    assert summary == 'photmjsr=0.8 var_rnoise=derived'

    assert seam.adapter_for(out) is rx
    with fits.open(out) as hdul:
        p, s = hdul[0].header, hdul['SCI'].header
        assert (p['TELESCOP'], p['DETECTOR'], p['FILTER']) == ('ROMAN', 'WFI11',
                                                               'F087')
        assert p['L2FILE'] == os.path.basename(l2)
        assert p['EXPOSURE'] == 2 and p['TWEAKREG'] == 'COMPLETE'
        assert p['XPOSURE'] == 290.0 and p['EFFEXPTM'] == 294.0
        assert p['DATE-OBS'] == '2027-01-01'
        assert p['EXPEND'] - p['EXPSTART'] == pytest.approx(294 / 86400, rel=1e-6)
        assert p['VARRSRC'] == 'derived' and p['CMPFRVER'] == 'abc1234'
        assert s['BUNIT'] == 'MJy/sr' and s['PHOTMJSR'] == 0.8
        assert s['PIXAR_A2'] == pytest.approx(0.0121, rel=1e-6)
        assert (s['V2_REF'], s['V3_REF'], s['ROLL_REF']) == (100.0, -200.0, 30.0)
        sci, dq = hdul['SCI'].data, hdul['DQ'].data
        ok = np.isfinite(data)
        np.testing.assert_allclose(sci[ok], 0.8 * data[ok], rtol=1e-6)
        # a non-finite pixel is zeroed and flagged
        assert sci[3, 4] == 0 and dq[3, 4] & 1
        assert dq[0, 0] == constants.JWST_DQ['JUMP_DET']
        np.testing.assert_allclose(hdul['VAR_POISSON'].data,
                                   0.64 * vp.astype(np.float32), rtol=1e-6)
        np.testing.assert_allclose(hdul['VAR_RNOISE'].data, 0.64 * 1e-4,
                                   rtol=0.05)
        np.testing.assert_allclose(hdul['ERR'].data[ok],
                                   0.8 * err.astype(np.float32)[ok], rtol=1e-6)
    assert rx.read_wcs(out)(32.0, 32.0) == pytest.approx((10.0, -45.0), abs=1e-9)


def test_ingest_uses_the_level2_read_noise_when_present(tmp_path):
    l2 = str(tmp_path / f'{VISIT}_0002_wfi11_f087_cal.asdf')
    _write_level2(l2, with_rnoise=True)
    out = str(tmp_path / rx.canonical_name(l2))
    assert ingest.convert(l2, out).endswith('var_rnoise=l2')
    np.testing.assert_allclose(fits.getdata(out, 'VAR_RNOISE'), 0.64 * 2e-4,
                               rtol=1e-3)


def test_ingest_refuses_a_file_without_photometry(tmp_path):
    import asdf

    l2 = str(tmp_path / f'{VISIT}_0002_wfi11_f087_cal.asdf')
    _write_level2(l2)
    with asdf.open(l2) as af:
        tree = {'roman': dict(af['roman'])}
        tree['roman']['meta'] = dict(tree['roman']['meta'])
        tree['roman']['meta']['photometry'] = {'conversion_megajanskys': None,
                                               'pixel_area': None}
        other = str(tmp_path / f'{VISIT}_0003_wfi11_f087_cal.asdf')
        asdf.AsdfFile(tree).write_to(other)
    with pytest.raises(ValueError, match='photometric conversion'):
        ingest.convert(other, str(tmp_path / 'x.fits'))




# --- download -----------------------------------------------------------------

def _square(ra, dec, half=0.06):
    return (f'POLYGON ICRS {ra - half} {dec - half} {ra + half} {dec - half} '
            f'{ra + half} {dec + half} {ra - half} {dec + half}')


class _FakeMissions:
    """Stands in for ``MastMissions(mission='roman')``."""

    def __init__(self, rows):
        from astropy.table import Table
        # A row without an exposure type is science imaging.
        rows = [tuple(r) + ('WFI_IMAGE',) if len(r) == 5 else tuple(r)
                for r in rows]
        self.rows = Table(rows=rows, names=(
            'fileSetName', 'optical_element', 'exposure_time', 's_region',
            'visit_start_time', 'exposure_type'))
        self.asked_products = None

    def query_criteria(self, **criteria):
        assert criteria['program'] == '342'
        return self.rows

    def query_products(self, monkeypatch, drop=(), uncalibrated=()):
        """Serve the mission's ``list_products`` for these rows; the file
        sets in *drop* are left out of the first answer naming them, and
        those in *uncalibrated* have only an ``_uncal.asdf``."""
        from campfire_pipeline.common import query
        from campfire_pipeline.roman import download
        self.asked_products = []
        dropped = set()

        class Response:
            status_code = 200
            headers = {}

            def __init__(self, products):
                self.products = products

            def raise_for_status(self):
                pass

            def json(self):
                return {'products': self.products}

        def get(url, params=None, headers=None, timeout=None):
            assert url == f'{download.SEARCH_URL}/list_products'
            names = params['dataset_ids'].split(',')
            self.asked_products.append(names)
            out = []
            for n in names:
                if n in drop and n not in dropped:
                    dropped.add(n)
                    continue
                suffixes = (('_uncal.asdf',) if n in uncalibrated else
                            ('_cal.asdf', '_uncal.asdf', '_wcs.asdf'))
                for suffix in suffixes:
                    out.append({'filename': n + suffix, 'dataset': n,
                                'uri': f'{n}/{n}{suffix}', 'size': 1000})
            out.append({'filename': 'roman_wfi_dark_0632.asdf',
                        'uri': 'x/roman_wfi_dark_0632.asdf', 'size': 5})
            return Response(out)

        monkeypatch.setattr(query.requests, 'get', get)
        monkeypatch.setattr(query.time, 'sleep', lambda *a, **k: None)
        return self


_ROWS = [
    (f'{VISIT}_0001_wfi01_f158', 'F158', 193.0, _square(150.1, 2.2), '-'),
    (f'{VISIT}_0001_wfi02_f158', 'F158', 193.0, _square(151.0, 2.2), '-'),
    (f'{VISIT}_0001_wfi01_f062', 'F062', 225.0, _square(150.1, 2.2), '-'),
    (f'{VISIT}_0001_wfi01_grism', 'GRISM', 190.0, _square(150.1, 2.2), '-'),
    (f'{VISIT}_0001_wfi01_dark', 'DARK', 9.0, '', '-'),
    ('r00342_p_v01001001001001_149p03x27y36_f158', 'F158', 200.0,
     _square(150.1, 2.2), '-'),                              # a Level 3 sky cell
    (f'{VISIT}_0002_wfi03_f158', 'F158', 193.0, 'garbled', '-'),
]


def test_download_selects_level2_imaging_by_filter_and_cone():
    from campfire_pipeline.roman import download
    rows = _FakeMissions(_ROWS).rows
    everything = download.select_filesets(rows)
    assert sorted(everything) == sorted([
        f'{VISIT}_0001_wfi01_f158', f'{VISIT}_0001_wfi02_f158',
        f'{VISIT}_0001_wfi01_f062', f'{VISIT}_0002_wfi03_f158'])
    cone = [download.resolve_target('150.1 2.2', 5 / 60)]
    got = download.select_filesets(rows, ['F158'], cone)
    # off the cone dropped; an unreadable footprint kept
    assert sorted(got) == [f'{VISIT}_0001_wfi01_f158', f'{VISIT}_0002_wfi03_f158']
    assert got[f'{VISIT}_0001_wfi01_f158']['filter'] == 'f158'
    # a cone that only grazes the detector's corner still selects it
    corner = [download.resolve_target('150.17, 2.27', 1 / 60)]
    assert f'{VISIT}_0001_wfi01_f158' in download.select_filesets(
        rows, ['f158'], corner)


def test_download_selects_science_imaging_only():
    from campfire_pipeline.roman import download
    rows = _FakeMissions([
        (f'{VISIT}_0001_wfi01_f158', 'F158', 193.0, _square(150.1, 2.2), '-',
         'WFI_IMAGE'),
        (f'{VISIT}_0001_wfi02_f158', 'F158', 193.0, _square(150.1, 2.2), '-',
         'WFI_WFSC'),
        (f'{VISIT}_0001_wfi03_f158', 'F158', 193.0, _square(150.1, 2.2), '-',
         'WFI_WFSC'),
        (f'{VISIT}_0001_wfi01_grism', 'GRISM', 190.0, _square(150.1, 2.2), '-',
         'WFI_SPECTRAL'),
    ]).rows
    skipped = {}
    got = download.select_filesets(rows, skipped=skipped)
    assert list(got) == [f'{VISIT}_0001_wfi01_f158']
    assert skipped == {'WFI_WFSC': 2}


def test_download_target_can_be_a_sky_cell():
    from campfire_pipeline.roman import download
    # 149p03x33y40 is centred near (150.093, 2.206), 4.6 arcmin across
    rows = _FakeMissions([
        (f'{VISIT}_0001_wfi01_f158', 'F158', 193.0, _square(150.093, 2.206, 0.01), '-'),
        (f'{VISIT}_0001_wfi02_f158', 'F158', 193.0, _square(150.18, 2.206, 0.01), '-'),
        (f'{VISIT}_0001_wfi03_f158', 'F158', 193.0, _square(150.14, 2.206, 0.01), '-'),
    ]).rows
    got = download.select_filesets(
        rows, None, [download.resolve_target('149p03x33y40', 0.0)])
    assert sorted(got) == [f'{VISIT}_0001_wfi01_f158', f'{VISIT}_0001_wfi03_f158']


def test_download_sky_cell_across_ra_zero():
    from campfire_pipeline.roman import download
    # 000p00x50y50 spans RA 359.962 to 0.038: a footprint either side of 0
    # touches it, one 0.2 deg away does not
    rows = _FakeMissions([
        (f'{VISIT}_0001_wfi01_f158', 'F158', 193.0, _square(359.99, 0.0, 0.01), '-'),
        (f'{VISIT}_0001_wfi02_f158', 'F158', 193.0, _square(0.01, 0.0, 0.01), '-'),
        (f'{VISIT}_0001_wfi03_f158', 'F158', 193.0, _square(0.2, 0.0, 0.01), '-'),
    ]).rows
    got = download.select_filesets(
        rows, None, [download.resolve_target('000p00x50y50', 0.0)])
    assert sorted(got) == [f'{VISIT}_0001_wfi01_f158', f'{VISIT}_0001_wfi02_f158']


def test_download_writes_cal_files_under_raw_romanwfi(tmp_path, monkeypatch):
    from campfire_pipeline.common import query
    from campfire_pipeline.roman import download
    fake = _FakeMissions(_ROWS)
    fetched = []

    def fake_download(files, token=None, workers=4, desc='', failed=None):
        for f in files:
            assert f['_retrieve_url'] == download.RETRIEVE_URL
            f['_path'].parent.mkdir(parents=True, exist_ok=True)
            f['_path'].write_bytes(b'x' * f['size'])
            fetched.append(f['_path'])
        return 0

    monkeypatch.setattr(query, 'download_files', fake_download)
    fake.query_products(monkeypatch)
    raw = tmp_path / 'raw'
    errors = download.download_roman_data(
        342, str(raw), filters=['f158'], targets=['150.1 2.2'],
        radius_arcmin=5, client=fake)
    assert errors == 0
    names = sorted(p.relative_to(raw).as_posix() for p in fetched)
    assert names == [
        f'romanwfi/342/f158/{VISIT}_0001_wfi01_f158_cal.asdf',
        f'romanwfi/342/f158/{VISIT}_0002_wfi03_f158_cal.asdf']
    from astropy.table import Table
    manifest = Table.read(raw / 'romanwfi' / '342' / 'manifest.ecsv')
    assert sorted(manifest['detector']) == ['wfi01', 'wfi03']
    # a second run finds everything on disk and downloads nothing
    _fake_l2_reader(monkeypatch)
    fetched.clear()
    download.download_roman_data(342, str(raw), filters=['f158'],
                                 targets=['150.1 2.2'], radius_arcmin=5,
                                 client=fake, workers=1)
    assert fetched == []


def _many(n):
    return {f'{VISIT}_{i:04d}_wfi01_f158': {
        'fileSetName': f'{VISIT}_{i:04d}_wfi01_f158', 'filter': 'f158'}
        for i in range(1, n + 1)}


def test_download_lists_products_in_batches(monkeypatch):
    from campfire_pipeline.roman import download
    fake = _FakeMissions(_ROWS).query_products(monkeypatch)
    filesets = _many(60)
    files = download.cal_products(filesets, workers=2)
    assert [f['filename'] for f in files] == sorted(
        n + '_cal.asdf' for n in filesets)
    assert sorted(len(b) for b in fake.asked_products) == [10, 25, 25]


def test_download_asks_again_for_file_sets_a_batch_left_out(monkeypatch):
    from campfire_pipeline.roman import download
    filesets = _many(30)
    short = sorted(filesets)[3:7]
    fake = _FakeMissions(_ROWS).query_products(monkeypatch, drop=short)
    files = download.cal_products(filesets)
    assert len(files) == 30
    assert fake.asked_products[-1] == short


def test_download_skips_file_sets_not_calibrated_yet(monkeypatch, capsys):
    from campfire_pipeline.roman import download
    filesets = _many(5)
    raw_only = sorted(filesets)[1:3]
    fake = _FakeMissions(_ROWS).query_products(monkeypatch,
                                               uncalibrated=raw_only)
    files = download.cal_products(filesets)
    assert sorted(f['filename'] for f in files) == sorted(
        n + '_cal.asdf' for n in filesets if n not in raw_only)
    assert len(fake.asked_products) == 1          # not asked for again
    assert '2 file set(s) have no _cal.asdf' in capsys.readouterr().out


def test_download_refuses_an_incomplete_product_list(monkeypatch):
    from campfire_pipeline.common.query import MastTransientError
    from campfire_pipeline.roman import download
    filesets = _many(5)
    gone = sorted(filesets)[2]
    _FakeMissions(_ROWS).query_products(monkeypatch, drop=[gone])
    # dropped from every answer: three rounds, then an error naming it
    from campfire_pipeline.common import query
    real_get = query.requests.get

    def always_drop(url, params=None, **kw):
        r = real_get(url, params=params, **kw)
        r.products = [p for p in r.products
                      if not p['filename'].startswith(gone)]
        return r
    monkeypatch.setattr(query.requests, 'get', always_drop)
    with pytest.raises(MastTransientError, match=gone):
        download.cal_products(filesets)


# --- sky cells as tiles --------------------------------------------------------

# 149p03x27y36 as the CRDS sky map (roman_wfi_skycells_0002) lists it
_CELL = '149p03x27y36'
_CELL_X_TANGENT, _CELL_Y_TANGENT = 112899.5, 69699.5
_CELL_CORNERS = [(150.57111943, 1.87394698), (150.49476905, 1.87402046),
                 (150.49488175, 1.95035317), (150.57123735, 1.95027669)]


def test_skycell_grid_follows_from_its_name():
    from campfire_pipeline.imaging import skycells
    tile = skycells.skycell_tile(_CELL)
    assert tile['tangent_point'] == pytest.approx([148.84615384615384,
                                                   2.93953448643434])
    assert tile['rotation'] == 0.0
    assert tile['55mas'] == {'crpix': [_CELL_X_TANGENT + 1, _CELL_Y_TANGENT + 1],
                             'naxis': [5000, 5000]}
    got = np.array(skycells.skycell_corners(_CELL))
    dra = (got[:, 0] - np.array(_CELL_CORNERS)[:, 0]) * np.cos(np.radians(1.9))
    ddec = got[:, 1] - np.array(_CELL_CORNERS)[:, 1]
    assert np.hypot(dra, ddec).max() * 3.6e6 < 1.0   # mas
    assert skycells.region_prefix(148.846, 2.94) == '149p03'
    assert skycells.region_prefix(325.0, -0.4) == '325m00'
    with pytest.raises(ValueError, match='no projection region'):
        skycells.skycell_tile('149p04x27y36')
    assert not skycells.is_skycell('A1')


def test_the_two_sky_map_versions_name_different_cells():
    from campfire_pipeline.imaging import skycells

    # centres of 261p72x68y60 in the two CRDS maps' own cell tables
    def centre(version):
        w = skycells.skycell_wcs('261p72x68y60', version)
        return np.asarray(w.all_pix2world([[2500.5, 2500.5]], 1)[0])
    assert centre(2) == pytest.approx([256.5788753, 72.6168999], abs=1e-6)
    assert centre(1) == pytest.approx([263.5425114, 73.2364173], abs=1e-6)
    # version 1 is mirrored: east to the right
    assert skycells.skycell_wcs('261p72x68y60', 1).wcs.cdelt[0] > 0
    assert skycells.skycell_wcs('261p72x68y60', 2).wcs.cdelt[0] < 0
    # tiles (mosaics) are version 2 only
    v2 = skycells.skycell_wcs('261p72x68y60', 2)
    assert skycells.skycell_tile('261p72x68y60')['55mas']['crpix'] == list(v2.wcs.crpix)
    with pytest.raises(ValueError, match='version'):
        skycells.skycell_corners(_CELL, version=3)


def test_a_north_pole_grid_has_lonpole_180():
    from campfire_pipeline.imaging import skycells
    from campfire_pipeline.imaging.grid import TileGrid

    # 135p90x25y51 in the version 2 map's cell table
    corner = skycells.skycell_corners('135p90x25y51')[0]
    assert corner == pytest.approx((226.0756311, 88.1288079), abs=1e-6)
    grid = TileGrid(crval=(135.0, 90.0), crpix=(0.0, 0.0), shape=(10, 10),
                    rotation=0.0, pixel_scale=0.055)
    assert grid.wcs.wcs.lonpole == 180.0


def test_download_reads_a_sky_cell_in_either_version():
    from campfire_pipeline.roman import download
    rows = _FakeMissions([
        (f'{VISIT}_0001_wfi01_f158', 'F158', 193.0, _square(256.579, 72.617, 0.01), '-'),
        (f'{VISIT}_0001_wfi02_f158', 'F158', 193.0, _square(263.543, 73.236, 0.01), '-'),
    ]).rows
    for version, keep in ((2, 'wfi01'), (1, 'wfi02')):
        got = download.select_filesets(rows, None, [
            download.resolve_target('261p72x68y60', 0.0, skycell_version=version)])
        assert [k.split('_')[2] for k in got] == [keep]


def test_skycell_version_is_for_roman_only():
    from click.testing import CliRunner
    from campfire_pipeline.cli import download
    result = CliRunner().invoke(download, ['--program', '1234', '--instrument',
                                           'nircam', '--skycell-version', '1'])
    assert result.exit_code != 0 and 'Roman WFI' in result.output


def test_a_sky_cell_is_a_tile_of_any_field_and_always_55mas(fields_file):
    f = RomanField.load('deep', fields_file)
    assert _CELL not in f.tiles          # not drizzled unless named
    assert f.tile_pixel_scale(_CELL) == '55mas'
    assert f.tile_pixel_scale('t1') is None
    crpix, crval, shape, rotation = f.get_tile_wcs(_CELL, '55mas')
    assert crpix == [_CELL_X_TANGENT, _CELL_Y_TANGENT]    # 0-based
    assert shape == [5000, 5000] and rotation == 0.0
    with pytest.raises(ValueError, match='Roman sky cell'):
        f.get_tile_wcs(_CELL, '30mas')
    corners = np.array(f.get_tile_corners(_CELL))
    assert np.abs(corners - np.array(_CELL_CORNERS)).max() < 1e-5  # pixel centres
    with pytest.raises(ValueError, match='not found'):
        f.get_tile_corners('nope')


def test_resample_drizzles_a_sky_cell_at_55mas(fields_file, monkeypatch,
                                               tmp_path):
    from campfire_pipeline.nircam.steps import resample
    f = RomanField.load('deep', fields_file)
    monkeypatch.setattr(f, 'filter_dir', lambda *a, **k: str(tmp_path))
    seen = {}

    class Stop(Exception):
        pass

    def stop(name, fieldname, scale, tile, **kw):
        seen[tile] = scale
        raise Stop

    monkeypatch.setattr('campfire_pipeline.nircam.manifest.build_mosaic_name',
                        stop)
    for tile in (_CELL, 't1'):
        with pytest.raises(Stop):
            resample.resample_step('f158', [], f, {'pixel_scale': '60mas'},
                                   'v', tiles=[tile])
    assert seen == {_CELL: '55mas', 't1': '60mas'}


# --- region fields and relative tile names ---------------------------------------

def test_cell_names_expand_relative_to_a_region():
    from campfire_pipeline.imaging import skycells
    assert skycells.expand_cells('261p72x68y60') == ['261p72x68y60']
    assert skycells.expand_cells('x68y60', '261p72') == ['261p72x68y60']
    assert skycells.expand_cells('x67-68y59-60', '261p72') == [
        '261p72x67y59', '261p72x67y60', '261p72x68y59', '261p72x68y60']
    # a full name with a range needs no region, and its own prefix wins
    assert skycells.expand_cells('149p03x33y40-41', '261p72') == [
        '149p03x33y40', '149p03x33y41']
    with pytest.raises(ValueError, match='relative to a region'):
        skycells.expand_cells('x68y60')
    with pytest.raises(ValueError, match='low to high'):
        skycells.expand_cells('x70-66y60', '261p72')
    with pytest.raises(ValueError, match='no projection region'):
        skycells.expand_cells('x68y60', '999p99')
    assert not skycells.is_cells('t1') and not skycells.is_cells('x6-7y1')


REGION_TOML = """
config_version = 2

[nep.romanwfi]
filters = ["f158"]
files = ["r01084*"]

[261p72.romanwfi]
filters = ["f158"]
files = ["r01084*"]

[cosmos.tiling]
default = "main"

[cosmos.romanwfi]
filters = ["f158"]
files = ["r01049*"]

[nowhere.romanwfi]
filters = ["f158"]
files = ["r01049*"]

[nep.tiling.cells]
skymap = "roman"
region = "261p72"

[cosmos.tiling.main]
tangent_point = [150.1, 2.2]

[cosmos.tiling.cells]
skymap = "roman"
region = "149p03"

[nep.tiling.cells.tiles.x68y60.55mas]
crpix = [500.5, 500.5]
naxis = [1000, 1000]
"""


@pytest.fixture
def region_fields(tmp_path):
    p = tmp_path / 'fields.toml'
    p.write_text(REGION_TOML)
    return str(p)


def test_a_region_field_names_its_cells_relatively(region_fields):
    from campfire_pipeline.imaging import skycells
    f = RomanField.load('nep', region_fields)
    assert f.region == '261p72'
    assert f.tangent_point == skycells.region_tangent_point('261p72')
    assert list(f.tiles) == ['x68y60']
    assert f.resolve_tiles(None) is None
    assert f.resolve_tiles(['x68y60', 'x69y60', '261p72x69y60', 'x69-70y60']) == [
        'x68y60', '261p72x69y60', '261p72x70y60']
    with pytest.raises(ValueError, match='not found'):
        f.resolve_tiles(['t1'])
    # resolved names are tiles the field can drizzle
    crpix, crval, shape, _ = f.get_tile_wcs('261p72x69y60', '55mas')
    assert shape == [5000, 5000] and crval == list(f.tangent_point)


def test_a_field_named_after_a_region_is_on_it(region_fields):
    f = RomanField.load('261p72', region_fields)
    assert f.region == '261p72'
    assert f.resolve_tiles(['x68y60']) == ['261p72x68y60']


def test_a_region_keeps_an_explicit_tangent_point(region_fields):
    f = RomanField.load('cosmos', region_fields)
    assert f.tangent_point == (150.1, 2.2)
    assert f.resolve_tiles(['x33y40']) == ['149p03x33y40']


def test_a_field_needs_a_tangent_point_or_a_region(region_fields, tmp_path):
    with pytest.raises(ValueError, match=r'needs a \[nowhere.tiling\] table'):
        RomanField.load('nowhere', region_fields)
    p = tmp_path / 'bad.toml'
    p.write_text('config_version = 2\n[x.tiling.cells]\nskymap = "roman"\nregion = "999p99"\n[x.romanwfi]\nfilters = ["f158"]\n'
                 'files = ["r01049*"]\n')
    with pytest.raises(ValueError, match='not a projection region'):
        RomanField.load('x', str(p))
    # without a region, a relative name says what is missing
    p.write_text('config_version = 2\n[x.tiling.main]\ntangent_point = [1, 2]\n[x.romanwfi]\n'
                 'filters = ["f158"]\nfiles = ["r01049*"]\n')
    with pytest.raises(ValueError, match='relative to a region'):
        RomanField.load('x', str(p)).resolve_tiles(['x68y60'])


def test_tiles_option_resolves_against_the_field(region_fields):
    import click
    from campfire_pipeline.common.cli import resolve_tiles
    f = RomanField.load('nep', region_fields)
    assert resolve_tiles(f, ()) is None
    assert resolve_tiles(f, ('x70y60',)) == ['261p72x70y60']
    with pytest.raises(click.UsageError):
        resolve_tiles(f, ('nope',))


# --- the Level 2 files on disk --------------------------------------------------

@pytest.mark.parametrize('threads', [32, 1])    # stats in turn, and in threads
def test_disk_index_finds_files_by_name_and_caches_them(tmp_path, monkeypatch,
                                                        threads):
    from campfire_pipeline.roman import disk_index
    _fake_l2_reader(monkeypatch)
    monkeypatch.setattr(disk_index, 'STAT_THREADS', threads)
    raw = tmp_path / 'romanwfi'
    a = raw / '342' / 'f158' / f'{VISIT}_0001_wfi01_f158_cal.asdf'
    b = raw / 'merged' / f'{VISIT}_0001_wfi02_f087_cal.asdf'   # not where the downloader puts it
    for p in (a, b):
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b'x' * 10)
    (raw / '342' / 'f158' / f'{VISIT}_0001_wfi01_f158_wcs.asdf').write_bytes(b'')
    reads = []
    real = disk_index.read_file
    monkeypatch.setattr(disk_index, 'read_file',
                        lambda p: reads.append(p) or real(p))
    rows = disk_index.scan(raw)
    assert sorted(rows) == [f'{VISIT}_0001_wfi01_f158', f'{VISIT}_0001_wfi02_f087']
    assert rows[f'{VISIT}_0001_wfi02_f087']['path'] == str(b)
    assert len(reads) == 2 and (raw / 'index.ecsv').exists()
    # unchanged files come from the index
    assert disk_index.scan(raw) == rows and len(reads) == 2
    # a changed, a moved and a deleted file are noticed
    a.write_bytes(b'x' * 20)
    moved = raw / 'elsewhere' / b.name
    moved.parent.mkdir()
    b.rename(moved)
    rows = disk_index.scan(raw)
    assert rows[f'{VISIT}_0001_wfi01_f158']['size'] == 20
    assert rows[f'{VISIT}_0001_wfi02_f087']['path'] == str(moved)
    assert len(reads) == 4
    a.unlink()
    assert list(disk_index.scan(raw)) == [f'{VISIT}_0001_wfi02_f087']
    # a corrupt index is a cache miss, not an error
    (raw / 'index.ecsv').write_text('garbage')
    assert list(disk_index.scan(raw)) == [f'{VISIT}_0001_wfi02_f087']


def test_disk_index_refuses_a_name_on_disk_twice(tmp_path):
    from campfire_pipeline.roman import disk_index
    for d in ('342/f158', 'copy'):
        p = tmp_path / d / f'{VISIT}_0001_wfi01_f158_cal.asdf'
        p.parent.mkdir(parents=True)
        p.write_bytes(b'')
    with pytest.raises(disk_index.DuplicateFileError, match='on disk twice'):
        disk_index.scan(tmp_path)


def test_disk_index_flags_an_unreadable_file(tmp_path):
    from campfire_pipeline.roman import disk_index
    p = tmp_path / '342' / f'{VISIT}_0001_wfi01_f158_cal.asdf'
    p.parent.mkdir()
    p.write_bytes(b'not asdf')
    row = disk_index.scan(tmp_path)[f'{VISIT}_0001_wfi01_f158']
    assert row['exposure_type'] == disk_index.UNREADABLE


def test_disk_index_reads_identity_and_footprint_from_the_file(tmp_path):
    pytest.importorskip('asdf')
    from campfire_pipeline.roman import disk_index
    l2 = str(tmp_path / f'{VISIT}_0002_wfi11_f087_cal.asdf')
    _write_level2(l2)
    row = disk_index.read_file(l2)
    assert row['exposure_type'] == 'WFI_IMAGE'
    assert row['name'] == f'{VISIT}_0002_wfi11_f087'
    assert row['footprint'].startswith('POLYGON ICRS ')
    assert len(row['footprint'].split()) == 2 + 8


def test_a_file_is_stale_when_mast_is_newer_or_the_size_differs():
    from campfire_pipeline.roman.disk_index import is_stale
    row = {'size': 100, 'file_date': '2026-12-05T12:08:19'}
    assert not is_stale(row, '2026-12-04T19:40:45.123', 100)   # current: file newer
    assert is_stale(row, '2026-12-10T01:31:02', 100)            # reprocessed
    assert is_stale(row, '2026-12-04T19:40:45', 101)            # size alone
    assert not is_stale(row, '', None)                          # nothing to go by
    assert not is_stale({'size': 100, 'file_date': ''}, '2026-12-10', 100)


_IN_NEP = 'POLYGON ICRS 263.5 73.2 263.6 73.2 263.6 73.3 263.5 73.3'
_OUT_NEP = 'POLYGON ICRS 263.5 74.5 263.6 74.5 263.6 74.6 263.5 74.6'


def test_membership_is_globs_filters_imaging_and_footprint(tmp_path, monkeypatch):
    p = tmp_path / 'fields.toml'
    p.write_text('config_version = 2\n[nep.tiling.cells]\nskymap = "roman"\nregion = "261p72"\n[nep.romanwfi]\nfilters = ["f158"]\n'
                 'files = ["*"]\nskip = ["*_wfi13*"]\n'
                 '[one.tiling.cells]\nskymap = "roman"\nregion = "261p72"\n[one.romanwfi]\nfilters = ["f158"]\n'
                 'files = ["r01084*"]\n')
    monkeypatch.setenv('CAMPFIRE_ROOT', str(tmp_path / 'root'))
    names = {
        'r0108401001001001001_0001_wfi01_f158': ('WFI_IMAGE', _IN_NEP),   # in
        'r0108401001001001001_0001_wfi13_f158': ('WFI_IMAGE', _IN_NEP),   # skipped
        'r0108401001001001001_0001_wfi02_f087': ('WFI_IMAGE', _IN_NEP),   # other filter
        'r0103501001001001001_0001_wfi01_f158': ('WFI_WFSC', _IN_NEP),    # wavefront sensing
        'r0104901001001001001_0001_wfi01_f158': ('WFI_IMAGE', _OUT_NEP),  # off the region
        'r0109501001001001001_0001_wfi01_f158': ('WFI_IMAGE', _IN_NEP),   # another program
    }
    raw = tmp_path / 'root' / 'raw' / 'romanwfi' / 'anywhere'
    raw.mkdir(parents=True)
    for n in names:
        (raw / f'{n}_cal.asdf').write_bytes(b'')
    _fake_l2_reader(monkeypatch, types={n: t for n, (t, _) in names.items()},
                    footprints={n: fp for n, (_, fp) in names.items()})
    f = RomanField.load('nep', str(p))
    f.setup_workspace(str(tmp_path / 'root'))
    got = [os.path.basename(x).removesuffix('_cal.asdf')
           for x in f.get_l2_files('f158')]
    assert got == ['r0108401001001001001_0001_wfi01_f158',
                   'r0109501001001001001_0001_wfi01_f158']
    one = RomanField.load('one', str(p))
    one.setup_workspace(str(tmp_path / 'root'))
    assert [os.path.basename(x) for x in one.get_l2_files('f158')] == [
        'r0108401001001001001_0001_wfi01_f158_cal.asdf',
        'r0108401001001001001_0001_wfi13_f158_cal.asdf']   # no skip glob here
    # --tiles narrows to the named cells: the NEP files sit in 261p72x40y68
    assert len(f.get_l2_files('f158', tiles=['261p72x40y68'])) == 2
    assert f.get_l2_files('f158', tiles=['261p72x10y10']) == []


def test_a_bare_glob_needs_a_region(tmp_path):
    p = tmp_path / 'fields.toml'
    p.write_text('config_version = 2\n[x.tiling.main]\ntangent_point = [1, 2]\n[x.romanwfi]\nfilters = ["f158"]\n'
                 'files = ["*"]\n')
    with pytest.raises(ValueError, match=r'need a grid on the Roman sky map'):
        RomanField.load('x', str(p))
    # a skip glob may be anything
    p.write_text('config_version = 2\n[x.tiling.main]\ntangent_point = [1, 2]\n[x.romanwfi]\nfilters = ["f158"]\n'
                 'files = ["r01084*"]\nskip = ["*_wfi13*"]\n')
    assert RomanField.load('x', str(p)).skip == ['*_wfi13*']


def test_a_region_target_is_the_padded_region_box():
    from campfire_pipeline.roman import download
    area = [download.resolve_target('261p72', 0.0)]
    assert download.touches(_IN_NEP, area) and not download.touches(_OUT_NEP, area)
    # just past the box's top edge (Dec 73.75), within one cell: kept
    assert download.touches(
        'POLYGON ICRS 263.5 73.78 263.6 73.78 263.6 73.85 263.5 73.85', area)
    # across RA 0
    zero = [download.region_area('000p00')]
    assert download.touches('POLYGON ICRS 359.9 0 359.95 0 359.95 0.05 359.9 0.05', zero)
    assert download.touches('POLYGON ICRS 0.1 0 0.15 0 0.15 0.05 0.1 0.05', zero)


class _FieldMissions:
    """A mission search for the field download: rows per program, and a
    region search that returns all of them."""

    def __init__(self, rows):
        from astropy.table import Table
        names = ('fileSetName', 'optical_element', 'exposure_time', 's_region',
                 'visit_start_time', 'exposure_type', 'filedate')
        self.tables = {}
        for r in rows:
            self.tables.setdefault(str(int(r[0][1:6])), []).append(r)
        self.tables = {p: Table(rows=v, names=names)
                       for p, v in self.tables.items()}
        self.calls = []

    def query_criteria(self, **criteria):
        from astropy.table import vstack
        self.calls.append({k: v for k, v in criteria.items()
                           if k in ('program', 'ra', 'dec')})
        if 'program' in criteria:
            return self.tables.get(criteria['program'], self.tables[next(iter(self.tables))][:0])
        return vstack(list(self.tables.values()))


def _field_download_setup(tmp_path, monkeypatch, files):
    from campfire_pipeline.common import query
    from campfire_pipeline.roman import download
    p = tmp_path / 'fields.toml'
    p.write_text(f'config_version = 2\n[nep.tiling.cells]\nskymap = "roman"\nregion = "261p72"\n[nep.romanwfi]\nfilters = ["f158"]\n'
                 f'files = {files}\n')
    root = tmp_path / 'root'
    f = RomanField.load('nep', str(p))
    f.setup_workspace(str(root))
    fetched = []

    def fake_download(todo, token=None, workers=4, desc='', failed=None):
        for x in todo:
            x['_path'].parent.mkdir(parents=True, exist_ok=True)
            x['_path'].write_bytes(b'x' * x['size'])
            fetched.append(x['_path'])
        return 0

    monkeypatch.setattr(query, 'download_files', fake_download)
    sizes = {}

    def list_products(batch, token=None, workers=4, base_url=None):
        return [{'filename': b['fileSetName'] + '_cal.asdf',
                 'dataset': b['fileSetName'],
                 'uri': f"{b['fileSetName']}/{b['fileSetName']}_cal.asdf",
                 'size': sizes.get(b['fileSetName'], 1000)} for b in batch]
    monkeypatch.setattr(query, 'list_products_batched', list_products)
    return f, root / 'raw', fetched, sizes


def test_a_field_without_a_region_downloads_only_what_touches_its_tiles(
        tmp_path, monkeypatch):
    from campfire_pipeline.roman import download
    f, raw, fetched, _ = _field_download_setup(tmp_path, monkeypatch,
                                               '["r01084*"]')
    p = tmp_path / 'fields.toml'
    p.write_text('config_version = 2\n[deep.tiling.main]\ntangent_point = [263.55, 73.25]\n'
                 '[deep.tiling.main.tiles.t1.30mas]\n'
                 'crpix = [3001, 3001]\nnaxis = [6000, 6000]\n'
                 '[deep.romanwfi]\nfilters = ["f158"]\nfiles = ["r01084*"]\n')
    f = RomanField.load('deep', str(p))
    f.setup_workspace(str(tmp_path / 'root'))
    n = lambda i: f'r0108401001001001001_000{i}_wfi01_f158'
    rows = [(n(1), 'F158', 100.0, _IN_NEP, '-', 'WFI_IMAGE', '2026-12-05T10:00:00'),
            (n(2), 'F158', 100.0, _OUT_NEP, '-', 'WFI_IMAGE', '2026-12-05T10:00:00')]
    download.download_roman_field(f, str(raw), client=_FieldMissions(rows),
                                  workers=1)
    assert [x.name for x in fetched] == [f'{n(1)}_cal.asdf']


def test_field_download_fetches_new_and_stale_files_only(tmp_path, monkeypatch):
    from campfire_pipeline.roman import download
    f, raw, fetched, sizes = _field_download_setup(tmp_path, monkeypatch,
                                                   '["r01084*"]')
    n = lambda i: f'r0108401001001001001_{i:04d}_wfi01_f158'
    rows = [(n(i), 'F158', 100.0, _IN_NEP, '-', 'WFI_IMAGE', '2026-12-05T10:00:00')
            for i in range(1, 5)]
    rows.append((n(5), 'F158', 100.0, _OUT_NEP, '-', 'WFI_IMAGE', '2026-12-05T10:00:00'))
    rows.append(('r0108401001001001001_0006_wfi01_f158', 'F158', 100.0, _IN_NEP,
                 '-', 'WFI_WFSC', '2026-12-05T10:00:00'))
    client = _FieldMissions(rows)
    # on disk: 1 current, 2 reprocessed since (MAST newer), 3 moved elsewhere
    dates = {n(1): '2026-12-06T00:00:00', n(2): '2026-12-01T00:00:00',
             n(3): '2026-12-06T00:00:00'}
    for name, where in ((n(1), '1084/f158'), (n(2), '1084/f158'), (n(3), 'mine')):
        p = raw / 'romanwfi' / where / f'{name}_cal.asdf'
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b'x' * 1000)
    from campfire_pipeline.roman import disk_index

    def read(path):
        st = os.stat(path)
        name = disk_index.l2_name(path)
        return {'name': name, 'path': str(path), 'size': st.st_size,
                'mtime_ns': st.st_mtime_ns, 'file_date': dates.get(name, '2026-12-09T00:00:00'),
                'cal_version': '1.2.0', 'crds_context': 'roman_0104.pmap',
                'exposure_type': 'WFI_IMAGE', 'footprint': _IN_NEP}
    monkeypatch.setattr(disk_index, 'read_file', read)
    # one worker: a process pool would not see the patched reader
    assert download.download_roman_field(f, str(raw), client=client,
                                         workers=1) == 0
    got = sorted(p.relative_to(raw / 'romanwfi').as_posix() for p in fetched)
    assert got == [f'1084/f158/{n(2)}_cal.asdf',      # stale, replaced in place
                   f'1084/f158/{n(4)}_cal.asdf']      # new, to the standard path
    assert client.calls == [{'program': '1084'}]       # no region search
    # moved file 3 was current where it sat; nothing written beside it
    assert not (raw / 'romanwfi' / '1084' / 'f158' / f'{n(3)}_cal.asdf').exists()


def test_exposures_are_the_shared_canonicals_of_the_field_level2_files(
        tmp_path, monkeypatch):
    """A Roman field's exposures are the canonical files, in the shared tree,
    of its Level 2 files: nothing in its own directory (mosaics, an old
    per-field canonical) and no other field's exposure."""
    p = tmp_path / 'fields.toml'
    p.write_text('config_version = 2\n[nep.tiling.cells]\nskymap = "roman"\nregion = "261p72"\n[nep.romanwfi]\nfilters = ["f158"]\n'
                 'files = ["*", "r01084*"]\n')
    f = RomanField.load('nep', str(p))
    f.setup_workspace(str(tmp_path / 'root'))
    mine = 'r0108401001001001001_0001_wfi01_f158'
    other = 'r0109501001001001001_0001_wfi01_f158'       # outside the region
    raw = tmp_path / 'root' / 'raw' / 'romanwfi' / 'x'
    raw.mkdir(parents=True)
    for n in (mine, other):
        (raw / f'{n}_cal.asdf').write_bytes(b'')
    _fake_l2_reader(monkeypatch, footprints={mine: _IN_NEP, other: _OUT_NEP})
    exp = f.exposure_path(f'{mine}_cal.asdf')
    assert exp == str(tmp_path / 'root' / 'products' / 'romanwfi' / 'exposures'
                      / '1084' / 'f158' / 'r0108401001001001001_0001_wfi01.fits')
    assert f.get_exposure_files('f158') == []           # not ingested yet
    for path in (exp, f.exposure_path(f'{other}_cal.asdf')):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        open(path, 'w').close()
    d = tmp_path / 'root' / 'products' / 'romanwfi' / 'nep' / 'f158'
    for n in ('r0108401001001001001_0001_wfi01.fits',    # an old per-field copy
              'mosaic_romanwfi_nep_f158_x68y60.fits'):
        (d / n).write_bytes(b'')
    assert f.get_exposure_files('f158') == [exp]
    assert f.get_exposure_path('r0108401001001001001_0001_wfi01', 'f158') == exp
    assert f.get_exposure_files('f158', skip=['r01084*']) == []


def test_field_download_indexes_the_download_dir(tmp_path, monkeypatch):
    from campfire_pipeline.roman import download
    f, raw, fetched, _ = _field_download_setup(tmp_path, monkeypatch, '["r01084*"]')
    _fake_l2_reader(monkeypatch)
    name = 'r0108401001001001001_0001_wfi01_f158'
    # current in the field's default tree, absent from the download dir
    p = Path(f.raw_root) / '1084' / 'f158' / f'{name}_cal.asdf'
    p.parent.mkdir(parents=True)
    p.write_bytes(b'x')
    other = tmp_path / 'other' / 'raw'
    rows = [(name, 'F158', 1.0, _IN_NEP, '-', 'WFI_IMAGE', '')]
    download.download_roman_field(f, str(other), client=_FieldMissions(rows),
                                  workers=1)
    assert [x.relative_to(other).as_posix() for x in fetched] == [
        f'romanwfi/1084/f158/{name}_cal.asdf']


def test_field_download_says_why_a_program_has_nothing_in_the_field(
        tmp_path, monkeypatch, capsys):
    from campfire_pipeline.roman import download
    f, raw, fetched, _ = _field_download_setup(tmp_path, monkeypatch, '["r01084*"]')
    _fake_l2_reader(monkeypatch)
    n = lambda i, filt='f158': f'r0108401001001001001_{i:04d}_wfi01_{filt}'
    rows = [(n(1), 'F158', 1.0, _IN_NEP, '-', 'WFI_WFSC', ''),
            (n(2), 'F158', 1.0, _IN_NEP, '-', 'WFI_WFSC', ''),
            (n(3, 'f062'), 'F062', 1.0, _IN_NEP, '-', 'WFI_IMAGE', ''),
            (n(4), 'F158', 1.0, _OUT_NEP, '-', 'WFI_IMAGE', ''),
            (n(5, 'grism'), 'GRISM', 1.0, _IN_NEP, '-', 'WFI_SPECTRAL', '')]
    download.download_roman_field(f, str(raw), client=_FieldMissions(rows),
                                  workers=1)
    assert fetched == []
    assert ('program 1084: nothing in the field (5 search row(s): '
            '2 WFI_WFSC, not science imaging; 1 in other filters; '
            '1 not imaging (grism, prism or not Level 2); 1 outside the region)'
            ) in capsys.readouterr().out


@pytest.mark.parametrize('fails', [1, 2])
def test_field_download_retries_failed_files_once_at_the_end(
        tmp_path, monkeypatch, capsys, fails):
    from campfire_pipeline.common import query
    from campfire_pipeline.roman import download
    f, raw, fetched, _ = _field_download_setup(tmp_path, monkeypatch, '["r01084*"]')
    _fake_l2_reader(monkeypatch)
    monkeypatch.setattr(download, 'RETRY_WAIT_S', 0)
    n = lambda i: f'r0108401001001001001_{i:04d}_wfi01_f158'
    rows = [(n(i), 'F158', 1.0, _IN_NEP, '-', 'WFI_IMAGE', '') for i in (1, 2)]
    calls = []

    def flaky(todo, token=None, workers=4, desc='', failed=None):
        calls.append(sorted(x['filename'] for x in todo))
        for x in todo:
            if x['filename'].startswith(n(2)) and len(calls) <= fails:
                failed.append(x)            # failed; nothing left on disk
                continue
            x['_path'].parent.mkdir(parents=True, exist_ok=True)
            x['_path'].write_bytes(b'x' * x['size'])
        return 0

    monkeypatch.setattr(query, 'download_files', flaky)
    got = download.download_roman_field(f, str(raw), client=_FieldMissions(rows),
                                        workers=1)
    assert calls[1] == [f'{n(2)}_cal.asdf']             # one retry, the failed file
    assert len(calls) == 2
    out = capsys.readouterr().out
    if fails == 1:
        assert got == 0 and 'All 1 retried file(s) downloaded' in out
    else:
        assert got == 1
        assert f'failed twice' in out and f'  {n(2)}_cal.asdf' in out
    manifest = (raw / 'romanwfi' / '1084' / 'manifest.ecsv').read_text()
    assert n(1) in manifest and (n(2) in manifest) == (fails == 1)


def test_field_download_with_a_bare_glob_refreshes_programs_on_disk(
        tmp_path, monkeypatch):
    from campfire_pipeline.roman import download
    f, raw, fetched, _ = _field_download_setup(tmp_path, monkeypatch, '["*"]')
    on_disk = 'r0108401001001001001_0001_wfi01_f158'
    p = raw / 'romanwfi' / 'x' / f'{on_disk}_cal.asdf'
    p.parent.mkdir(parents=True)
    p.write_bytes(b'')
    _fake_l2_reader(monkeypatch, footprints={on_disk: _IN_NEP})
    rows = [(on_disk, 'F158', 1.0, _IN_NEP, '-', 'WFI_IMAGE', ''),
            ('r0109501001001001001_0001_wfi01_f158', 'F158', 1.0, _IN_NEP, '-',
             'WFI_IMAGE', '')]
    client = _FieldMissions(rows)
    download.download_roman_field(f, str(raw), client=client, workers=1)
    assert client.calls == [{'program': '1084'}]       # 1095 is not on disk
    assert fetched == []
    # discovery reports 1095 and, asked to, downloads it
    client.calls.clear()
    download.download_roman_field(f, str(raw), client=client, discover_new=True,
                                  download_discovered=True, workers=1)
    assert list(client.calls[0]) == ['dec']             # one range, the band
    assert [x.name for x in fetched] == [
        'r0109501001001001001_0001_wfi01_f158_cal.asdf']


def test_discovery_reports_programs_the_globs_leave_out(tmp_path, monkeypatch,
                                                        capsys):
    from campfire_pipeline.roman import download
    f, raw, fetched, _ = _field_download_setup(tmp_path, monkeypatch,
                                               '["r01084*"]')
    _fake_l2_reader(monkeypatch)
    rows = [('r0108401001001001001_0001_wfi01_f158', 'F158', 1.0, _IN_NEP, '-',
             'WFI_IMAGE', ''),
            ('r0109501001001001001_0001_wfi01_f158', 'F158', 1.0, _IN_NEP, '-',
             'WFI_IMAGE', '')]
    download.download_roman_field(f, str(raw), client=_FieldMissions(rows),
                                  discover_new=True, download_discovered=True,
                                  workers=1)
    out = capsys.readouterr().out
    assert 'program 1095: f158 1  (not in `files`)' in out
    assert [x.name for x in fetched] == [
        'r0108401001001001001_0001_wfi01_f158_cal.asdf']


def test_region_search_takes_the_narrower_range_and_splits_at_the_cap(monkeypatch):
    from astropy.table import Table
    from campfire_pipeline.roman import download

    class Client:
        def __init__(self, cap_first=False):
            self.calls, self.cap_first = [], cap_first

        def query_criteria(self, limit=None, select_cols=None, **c):
            self.calls.append(c)
            n = limit if self.cap_first and len(self.calls) == 1 else 1
            return Table({'fileSetName': [f'r{len(self.calls):05d}_x'] * n})

    def cols(prefix, **kw):
        c = Client(**kw)
        download.search_region(prefix, client=c)
        return c.calls

    assert list(cols('261p72')[0]) == ['dec']           # high Dec: the band
    assert list(cols('149p03')[0]) == ['ra']            # equator: the RA range
    assert [list(c) for c in cols('000p00')] == [['ra'], ['ra']]  # across RA 0
    assert list(cols('135p90')[0]) == ['dec']           # a pole
    monkeypatch.setattr(download, 'QUERY_LIMIT', 3)
    calls = cols('261p72', cap_first=True)
    lo, hi = (float(x) for x in calls[0]['dec'].split('..'))
    mid = (lo + hi) / 2
    assert [c['dec'] for c in calls[1:]] == [f'{lo:.6f}..{mid:.6f}',
                                            f'{mid:.6f}..{hi:.6f}']


def test_disk_index_scan_keeps_what_it_read_when_stopped(tmp_path,
                                                         monkeypatch):
    """The index is saved as the scan goes, so a scan that is stopped is
    picked up where it was, and it says how far it is."""
    from campfire_pipeline.roman import disk_index
    _fake_l2_reader(monkeypatch)
    monkeypatch.setattr(disk_index, 'SAVE_EVERY', 2)
    raw = tmp_path / 'romanwfi'
    files = [raw / '342' / 'f158' / f'{VISIT}_0001_wfi{n:02d}_f158_cal.asdf'
             for n in range(1, 6)]
    for p in files:
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b'x' * 10)
    real = disk_index.read_file_or_flag
    reads = []

    def stops(path):
        if len(reads) == 3:
            raise KeyboardInterrupt
        reads.append(path)
        return real(path)

    with pytest.raises(KeyboardInterrupt):
        disk_index.scan(raw, read=stops)
    reads.clear()
    said = []
    rows = disk_index.scan(raw, read=lambda p: reads.append(p) or real(p),
                           log=said.append)
    assert len(rows) == 5 and len(reads) == 3        # two were kept
    assert any('reading 3 of 5' in line for line in said)
    assert any('2 of 3 read' in line for line in said)
    # with worker processes (which read the fake files as they are:
    # unreadable), every file still gets its row
    (raw / 'index.ecsv').unlink()
    assert sorted(disk_index.scan(raw, processes=2)) == sorted(rows)
