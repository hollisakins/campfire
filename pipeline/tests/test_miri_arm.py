"""The MIRI imaging arm: field table, config routing, stamps, and the step
numerics on synthetic frames (no jwst pipeline calls)."""

import os

import numpy as np
import pytest

from campfire_pipeline.common import cfp
from campfire_pipeline.config import get_step_config, load_config
from campfire_pipeline.miri import constants, masks
from campfire_pipeline.miri.field import MiriField
from campfire_pipeline.nircam.field import Field
from campfire_pipeline.imaging.status import StepStatus

FIELDS_TOML = """
config_version = 2

[goodss.nircam]
filters = ["f444w"]
files = ["jw01180*"]

[goodss.miri]
filters = ["f770w", "f2100w"]
files = ["jw01207*"]
skip = ["jw01207001001_05101_00001*"]

[miri_only.miri]
filters = "f770w"
files = "jw01207*"

[goodss.tiling.main]
tangent_point = [53.15, -27.81]

[goodss.nircam.bkg]
subtract_2d = false

[goodss.miri.superbg]
min_pool = 8

[miri_only.tiling.main]
tangent_point = [10.0, 2.0]

[goodss.tiling.main.tiles.t1.60mas]
crpix = [500.5, 500.5]
naxis = [1000, 1000]
"""


@pytest.fixture
def fields_file(tmp_path):
    p = tmp_path / 'fields.toml'
    p.write_text(FIELDS_TOML)
    return str(p)


def test_miri_field_reads_its_sub_table(fields_file):
    f = MiriField.load('goodss', fields_file)
    assert f.instrument == 'miri'
    assert f.filters == ['f770w', 'f2100w']
    assert f.files == ['jw01207*']
    assert f.skip == ['jw01207001001_05101_00001*']
    assert f.step_overrides == {'superbg': {'min_pool': 8}}
    # tangent point and tiles are the field's, shared with NIRCam
    assert f.tangent_point == (53.15, -27.81)
    assert list(f.tiles) == ['t1']


def test_nircam_field_ignores_the_miri_table(fields_file):
    f = Field.load('goodss', fields_file)
    assert f.instrument == 'nircam'
    assert f.filters == ['f444w']
    assert f.step_overrides == {'bkg': {'subtract_2d': False}}
    assert list(f.tiles) == ['t1']          # `miri` is not a tile


def test_miri_only_field_and_missing_table(fields_file):
    f = MiriField.load('miri_only', fields_file)
    assert f.filters == ['f770w'] and f.tiles == {}
    with pytest.raises(ValueError, match=r'\[miri_only\.nircam\]'):
        Field.load('miri_only', fields_file)     # no NIRCam table
    p = fields_file.replace('fields.toml', 'other.toml')
    with open(p, 'w') as fh:
        fh.write('config_version = 2\n[x.tiling.main]\ntangent_point = [1, 2]\n[x.nircam]\nfilters = ["f444w"]\n'
                 'files = ["jw01180*"]\n')
    with pytest.raises(ValueError, match=r'\[x\.miri\]'):
        MiriField.load('x', p)


def test_workspace_directories(fields_file, tmp_path):
    f = MiriField.load('goodss', fields_file)
    f.setup_workspace(str(tmp_path))
    root = str(tmp_path)
    assert f.raw_root == f'{root}/raw/miri'
    assert f.filter_dir('f770w') == f'{root}/products/miri/goodss/f770w'
    assert f.filter_dir('f770w', work=True) == (
        f'{root}/products/miri_work/goodss/f770w')
    assert f.superbg_dir == f'{root}/reference/miri/goodss/superbg'
    assert f.mask_dir == f'{root}/reference/miri/goodss/masks'
    # one reference catalog per field, shared with NIRCam
    assert f.refcat_dir == f'{root}/reference/nircam/goodss/astrom_cats'
    n = Field.load('goodss', fields_file)
    n.setup_workspace(str(tmp_path))
    assert n.filter_dir('f444w') == f'{root}/products/nircam/goodss/f444w'
    assert n.filter_dir('f444w', work=True) == (
        f'{root}/products/nircam_work/goodss/f444w')
    assert n.refcat_dir == f.refcat_dir


def test_auxiliary_exposures_are_a_view_outside_the_field(fields_file,
                                                         tmp_path):
    """`auxiliary` globs select exposures that live in the work tree, so the
    steps that read the field (bkg, align, combine) cannot pick them up."""
    assert MiriField.load('goodss', fields_file).auxiliary == []
    p = tmp_path / 'aux.toml'
    p.write_text(FIELDS_TOML.replace(
        'skip = ["jw01207001001_05101_00001*"]',
        'skip = ["jw01207001001_05101_00001*"]\n'
        'auxiliary = ["jw02732{001,002}*"]'))
    f = MiriField.load('goodss', str(p))
    assert f.auxiliary == ['jw02732001*', 'jw02732002*']
    f.setup_workspace(str(tmp_path))
    aux = f.auxiliary_field()
    assert aux.files == f.auxiliary and aux.skip == [] and aux.is_auxiliary
    assert aux.auxiliary_field() is None
    aux_dir = f'{tmp_path}/products/miri_work/goodss/f770w/auxiliary'
    assert aux.filter_dir('f770w') == aux_dir
    assert f.filter_dir('f770w') == f'{tmp_path}/products/miri/goodss/f770w'
    # an exposure of each kind: each view finds only its own
    for d, name in ((f.filter_dir('f770w'), 'jw01207002001_02101_00001_mirimage'),
                    (aux_dir, 'jw02732001001_02101_00001_mirimage')):
        os.makedirs(d, exist_ok=True)
        open(os.path.join(d, name + '.fits'), 'w').close()
    own = [os.path.basename(x) for x in f.get_exposure_files('f770w')]
    other = [os.path.basename(x) for x in aux.get_exposure_files('f770w')]
    assert own == ['jw01207002001_02101_00001_mirimage.fits']
    assert other == ['jw02732001001_02101_00001_mirimage.fits']
    assert aux.get_exposure_path('jw02732001001_02101_00001_mirimage',
                                 'f770w').startswith(aux_dir)
    # the same glob cannot be both
    p.write_text(FIELDS_TOML.replace(
        'skip = ["jw01207001001_05101_00001*"]', 'auxiliary = ["jw01207*"]'))
    with pytest.raises(ValueError, match='both'):
        MiriField.load('goodss', str(p))
    p.write_text(FIELDS_TOML.replace(
        'skip = ["jw01207001001_05101_00001*"]', 'auxiliary = ["smacs*"]'))
    with pytest.raises(ValueError, match='jwNNNNN'):
        MiriField.load('goodss', str(p))


def test_superbg_read_undoes_the_step_without_its_stamp(tmp_path):
    """`reset --from superbg` clears CFP_SBKG and leaves the data: the next
    run must still start from the frame before the template and the step's
    own flags."""
    from astropy.io import fits
    from campfire_pipeline.miri.steps.superbg import _read
    sci = np.full((8, 8), 5.0, np.float32)
    template = np.full((8, 8), 2.0, np.float32)
    dq = np.zeros((8, 8), np.uint32)
    dq[0, 0] = 1                       # bad before the step
    dq[1, 1] = 1                       # flagged by the step
    dq[2, 2] = 4                       # another flag, untouched
    added = np.zeros((8, 8), np.uint8)
    added[1, 1] = 1
    hdr = fits.Header({'SUBARRAY': 'FULL', 'EXPMID': 60000.0})
    p = str(tmp_path / 'e.fits')
    fits.HDUList([
        fits.PrimaryHDU(header=hdr),
        fits.ImageHDU(sci - template, name='SCI'),
        fits.ImageHDU(np.ones((8, 8), np.float32), name='ERR'),
        fits.ImageHDU(dq, name='DQ'),
        fits.ImageHDU(template, name='SUPERBG'),
        fits.ImageHDU(added, name='SBKGDQ'),
    ]).writeto(p)
    d = _read(p)                       # no CFP_SBKG in the header
    assert np.allclose(d['sci'], 5.0)
    assert d['dq'][0, 0] == 1 and d['dq'][1, 1] == 0 and d['dq'][2, 2] == 4


def test_step_config_follows_the_field_instrument(fields_file):
    config = load_config(None)
    m = MiriField.load('goodss', fields_file)
    n = Field.load('goodss', fields_file)
    sb = get_step_config('superbg', config, m)
    assert sb['min_pool'] == 8 and sb['warm_nsigma'] == 5.0
    assert get_step_config('bkg', config, m)['subtract_2d'] is True
    assert get_step_config('bkg', config, n)['subtract_2d'] is False
    assert get_step_config('resample', config, m)[
        'mosaic_name'].startswith('mosaic_miri_')
    assert get_step_config('resample', config, n)[
        'mosaic_name'].startswith('mosaic_nircam_')
    # align: NIRCam's table with MIRI's differences on top
    am = get_step_config('align', config, m)
    an = get_step_config('align', config, n)
    assert am['tie']['detector_shift'] == 'none'
    assert an['tie']['detector_shift'] == 'sw'
    assert am['psf_fwhm_by_filter']['f770w'] == 2.4
    assert am['max_residual_arcsec'] == an['max_residual_arcsec']
    assert 'f770w' not in an['psf_fwhm_by_filter']


def test_miri_keyset_and_step_status(tmp_path):
    from astropy.io import fits
    assert 'CFP_SBKG' in cfp.MIRI.keys and 'CFP_SBKG' not in cfp.NIRCAM.keys
    order = cfp.MIRI.keys
    assert order.index('CFP_EDGE') < order.index('CFP_SBKG') < order.index(
        'CFP_BKG')
    p = str(tmp_path / 'e.fits')
    hdu = fits.PrimaryHDU()
    hdu.header.update(cfp.format(keyset=cfp.MIRI, CFP_SBKG='epoch=0'))
    hdu.header.update(cfp.format(CFP_EDGE=None))
    hdu.writeto(p)
    st = StepStatus.scan([p], keys=cfp.MIRI.keys)
    assert st.has(p, 'CFP_SBKG') and st.has(p, 'CFP_EDGE')
    assert not st.has(p, 'CFP_BKG')
    with pytest.raises(ValueError):
        StepStatus.scan([p]).has(p, 'CFP_SBKG')      # not on NIRCam's chain
    cfp.clear_from(p, 'CFP_SBKG', keyset=cfp.MIRI)
    assert cfp.get_steps(p, keyset=cfp.MIRI).keys() == {'CFP_EDGE'}


def test_edge_mask_lyot_only_margin():
    """lyot_rows and lyot_columns flag the Lyot field's margin alone."""
    from campfire_pipeline.miri.steps.edge import edge_mask
    m = edge_mask(constants.FULL_SHAPE, 'FULL', 0, 0, lyot_rows=16,
                  lyot_columns=8)
    lr, lc = constants.LYOT
    assert m[lr.stop - 16:lr.stop, lc].all() and m[lr.start:lr.start + 16, lc].all()
    assert m[lr, lc.start:lc.start + 8].all() and not m[lr.start + 20, lc.start + 20]
    assert not m[constants.IMAGER].any()
    both = edge_mask(constants.FULL_SHAPE, 'FULL', 4, 0, lyot_rows=16)
    rs, cs = constants.IMAGER
    assert both[rs.start:rs.start + 4, cs].all() and not both[rs.start + 4, cs].any()
    assert both[lr.stop - 16:lr.stop, lc].all()


def test_edge_mask_margins_each_region():
    from campfire_pipeline.miri.steps.edge import edge_mask
    m = edge_mask(constants.FULL_SHAPE, 'FULL', rows=16, columns=0)
    rs, cs = constants.IMAGER
    assert m[rs.start:rs.start + 16, cs].all() and m[rs.stop - 16:rs.stop, cs].all()
    assert not m[rs.start + 16:rs.stop - 16, cs].any()
    lr, lc = constants.LYOT
    assert m[lr.start:lr.start + 16, lc].all() and not m[lr.start + 20, lc].any()
    assert not edge_mask(constants.FULL_SHAPE, 'FULL', 0, 0).any()
    side = edge_mask(constants.FULL_SHAPE, 'FULL', 0, 5)
    assert side[500, cs.start:cs.start + 5].all() and not side[500, cs.start + 5]
    # everything the background steps do not reduce is flagged as well
    from campfire_pipeline.miri.steps.edge import unreduced_mask
    out = unreduced_mask(constants.FULL_SHAPE, 'FULL')
    assert out[300, 320] and out[100, 100]
    assert not out[constants.IMAGER].any() and not out[constants.LYOT].any()


def test_mask_scale_factor_grows_with_the_psf():
    cfg = {}
    assert masks.scale_factor('f560w', cfg) == 0.5
    assert masks.scale_factor('f770w', cfg) == 0.5
    assert masks.scale_factor('f2100w', cfg) == pytest.approx(
        0.5 * 0.674 / 0.269)
    assert masks.scale_factor('f2100w',
                              {'pixel_scale_factor': {'f2100w': 0.7}}) == 0.7


def test_resample_config_scaled_per_filter():
    from campfire_pipeline.miri.orchestrate import scaled_resample_config
    cfg = load_config(None)['miri']['resample']
    assert scaled_resample_config(cfg, 'f770w') == cfg
    assert scaled_resample_config(cfg, 'f560w') == cfg
    out = scaled_resample_config(cfg, 'f2100w')
    k = 0.674 / 0.269
    assert out['bg_box_size'] == round(cfg['bg_box_size'] * k)
    assert out['ring_radius_in'] == round(cfg['ring_radius_in'] * k)
    assert all(v % 2 == 1 for v in out['tier_dilate_size'])
    assert out['tier_npixels'][0] == round(cfg['tier_npixels'][0] * k * k)
    assert out['tier_nsigma'] == cfg['tier_nsigma']
    off = scaled_resample_config({**cfg, 'bkgsub_psf_scaling': False},
                                 'f2100w')
    assert off['bg_box_size'] == cfg['bg_box_size']


def test_align_config_scaled_per_filter():
    from campfire_pipeline.miri.orchestrate import scaled_align_config
    from campfire_pipeline.imaging.align import tie
    config = load_config(None)
    cfg = dict(config['nircam']['align'])
    cfg.update({k: v for k, v in config['miri']['align'].items()
                if k != 'tie'})
    cfg['tie'] = config['miri']['align']['tie']
    assert scaled_align_config(cfg, 'f560w') == cfg
    out = scaled_align_config(cfg, 'f2100w')
    k = 0.674 / 0.269
    assert out['match_radius'] == pytest.approx(cfg['match_radius'] * k)
    assert out['tie']['link_radius'] == pytest.approx(
        tie.DEFAULTS['link_radius'] * k)
    assert out['tie']['snr_min'] == 20.0 and out['snr_thresh'] == 2.0
    assert out['tie']['detector_shift'] == 'none'
    assert out['tie_min_matched'] == cfg['tie_min_matched']
    off = scaled_align_config({**cfg, 'psf_scaling': False}, 'f2100w')
    assert off['match_radius'] == cfg['match_radius']


def test_reference_catalog_per_filter():
    from campfire_pipeline.miri.orchestrate import filter_align_config
    from campfire_pipeline.nircam.orchestrate import align_catalogs
    cfg = {'absolute': 'gaia.ecsv', 'reference': 'field.ecsv',
           'psf_scaling': False,
           'reference_by_filter': {'F1800W': 'from_f1500w.ecsv'}}
    assert filter_align_config(cfg, 'f770w')['reference'] == 'field.ecsv'
    out = filter_align_config(cfg, 'f1800w')
    assert out['reference'] == 'from_f1500w.ecsv'
    assert align_catalogs(out, '/cats') == ('/cats/gaia.ecsv',
                                            '/cats/from_f1500w.ecsv')
    # a filter-only reference, with no field-wide one
    only = filter_align_config(
        {'absolute': 'gaia.ecsv', 'psf_scaling': False,
         'reference_by_filter': {'f1800w': 'x.ecsv'}}, 'f1500w')
    assert align_catalogs(only, '/cats') == ('/cats/gaia.ecsv', None)


def test_borrow_plan_is_checked(fields_file):
    import dataclasses
    from campfire_pipeline.miri.orchestrate import borrow_plan
    config = load_config(None)
    f = MiriField.load('goodss', fields_file)
    assert borrow_plan(f, config) == {}

    def with_borrow(table):
        return dataclasses.replace(f, step_overrides={'align': {'borrow': table}})
    assert borrow_plan(with_borrow({'F2100W': 'f770w'}), config) == {
        'f2100w': 'f770w'}
    with pytest.raises(ValueError, match='filters of the field'):
        borrow_plan(with_borrow({'f2100w': 'f1500w'}), config)
    with pytest.raises(ValueError, match='itself borrows'):
        borrow_plan(with_borrow({'f2100w': 'f770w', 'f770w': 'f2100w'}),
                    config)


def test_borrowed_visit_map_recovers_a_shift_and_rotation():
    from campfire_pipeline.imaging.align import borrow, tiemap
    rng = np.random.default_rng(3)
    truth = dict(ra0=53.1, dec0=-27.8, rac=53.1, decc=-27.8, dx=-30.0,
                 dy=45.0, xx=0.0, xy=-8.0, yx=8.0, yy=0.0)
    disp = []
    for k in range(4):
        ra = 53.1 + rng.uniform(-0.015, 0.015, 49)
        dec = -27.8 + rng.uniform(-0.015, 0.015, 49)
        ra1, dec1 = tiemap.apply_to_sky(ra, dec, truth)
        if k == 3:                       # one exposure with a pointing glitch
            dec1 = dec1 + 0.9 / 3600
        disp.append((ra, dec, ra1, dec1))
    m, stats = borrow.fit_visit_map(disp, outlier_mas=50.0)
    assert stats['n_exposures'] == 3 and stats['n_rejected'] == 1
    assert stats['rms_mas'] < 0.01
    ra = 53.1 + rng.uniform(-0.015, 0.015, 30)
    dec = -27.8 + rng.uniform(-0.015, 0.015, 30)
    assert np.max(tiemap.difference_mas(ra, dec, m, truth)) < 0.01
    # the stamp follows the map: same map, same stamp
    assert borrow.borrowed_value('f770w', m) == borrow.borrowed_value(
        'f770w', dict(m))
    assert borrow.borrowed_value('f770w', m) != borrow.borrowed_value(
        'f770w', dict(m, dx=m['dx'] + 1.0))


def _full_frame(seed=0, noise=1.0):
    rng = np.random.default_rng(seed)
    sci = rng.normal(0, noise, constants.FULL_SHAPE).astype(np.float32)
    dq = np.zeros(constants.FULL_SHAPE, np.uint32)
    region = constants.region_mask(constants.FULL_SHAPE)
    dq[~region] = 1 | 2 ** 9            # DO_NOT_USE | NON_SCIENCE
    return sci, dq, region


def test_bkg_frame_removes_levels_rows_columns_and_gradient():
    from campfire_pipeline.miri.steps.bkg import reduce_frame
    sci, dq, region = _full_frame()
    rng = np.random.default_rng(1)
    ny, nx = sci.shape
    truth = np.zeros(sci.shape)
    truth[constants.IMAGER] += 20.0
    truth[constants.LYOT] += 23.0                       # its own level
    truth += rng.normal(0, 0.5, ny)[:, None]            # row levels
    truth += rng.normal(0, 0.5, nx)[None, :]            # column levels
    truth += 2.0 * np.linspace(-1, 1, nx)[None, :]      # a gradient
    sci = (sci + truth).astype(np.float32)
    err = np.ones(sci.shape, np.float32)
    var = np.full(sci.shape, 0.25, np.float32)   # total variance 4x too small
    cfg = load_config(None)['miri']['bkg']
    corr, srcmask, good, factor, level = reduce_frame(
        sci, err, dq, var, 'f770w', 'FULL', cfg)
    resid = sci - corr
    for reg in (constants.IMAGER, constants.LYOT):
        sky = (good & ~srcmask)[reg]
        assert abs(np.median(resid[reg][sky])) < 0.05
        assert np.std(resid[reg][sky]) < 1.1
    assert np.all(corr[~region] == 0)
    assert factor == pytest.approx(4.0, rel=0.15)
    assert 15 < level < 25


@pytest.mark.slow
def test_superbg_group_recovers_pattern_and_warm_pixels():
    from campfire_pipeline.miri.steps.superbg import reduce_group
    rng = np.random.default_rng(2)
    n = 14
    shape = constants.FULL_SHAPE
    region = constants.region_mask(shape)
    pattern = 3.0 * rng.normal(0, 1, shape)
    pattern[500, 700] += 60.0                           # a warm pixel
    sci = (rng.normal(0, 1, (n,) + shape) + pattern
           + rng.uniform(100, 110, n)[:, None, None]).astype(np.float32)
    err = np.ones(sci.shape, np.float32)
    good = np.broadcast_to(region, sci.shape).copy()
    cfg = dict(load_config(None)['miri']['superbg'], mask_iterations=1,
               pool='time')   # auto needs files and the bkg step
    mask_cfg = load_config(None)['miri']['bkg']['mask']
    out = reduce_group(sci, err, good, np.zeros(n), np.arange(n) // 4,
                       'f770w', cfg, mask_cfg)
    assert out['cover'][:, region].mean() > 0.99
    resid = sci[0] - out['template'][0] - out['levels'][0]
    sky = region & out['cover'][0] & ~out['srcmask'][0]
    assert np.std(resid[sky]) < 1.15                    # was 3.2 with pattern
    assert out['warm'][:, 500, 700].all()
    assert out['warm'][0].sum() < 0.002 * region.sum()
    stack, warm, members, coverage = out['stacks'][0]
    assert len(members) == n and coverage[region].max() <= n
    assert not out['short'].any()
    assert out['srcmask'][:, region].mean() < 0.2       # noise is not masked


def test_expmap_command_writes_the_miri_fields_maps(fields_file, tmp_path, monkeypatch):
    """`cfpipe miri expmap` is NIRCam's exposure-map code on the MIRI field:
    the maps and the layout land under products/miri/<field>/."""
    import json
    from astropy.io import fits
    from click.testing import CliRunner
    from campfire_pipeline.miri import cli

    monkeypatch.setenv('CAMPFIRE_ROOT', str(tmp_path))
    f = MiriField.load('goodss', fields_file)
    f.setup_workspace(str(tmp_path))

    def exposure(filt, name, ra):
        sci = fits.ImageHDU(np.zeros((4, 4), np.float32), name='SCI')
        sci.header['S_REGION'] = (
            f'POLYGON ICRS {ra} -27.80 {ra + 0.03} -27.80 {ra + 0.03} -27.77 {ra} -27.77')
        prim = fits.PrimaryHDU()
        prim.header['XPOSURE'] = 100.0
        fits.HDUList([prim, sci]).writeto(os.path.join(f.filter_dir(filt), name))

    exposure('f770w', 'jw01207002001_02101_00001_mirimage.fits', 53.10)
    exposure('f770w', 'jw01207002001_02101_00002_mirimage.fits', 53.11)
    exposure('f2100w', 'jw01207002001_02103_00001_mirimage.fits', 53.10)
    monkeypatch.setattr(cli, '_setup', lambda config, field: (None, f))

    res = CliRunner().invoke(cli.main, ['expmap', '--field', 'goodss'])
    assert res.exit_code == 0, res.output
    products = tmp_path / 'products' / 'miri' / 'goodss'
    data = fits.getdata(products / 'f770w' / 'expmap_goodss_f770w.fits')
    assert data.max() == 200.0                      # the two dithers overlap
    assert (products / 'f770w' / 'expmap_goodss_f770w.png').exists()
    assert (products / 'f2100w' / 'expmap_goodss_f2100w.fits').exists()
    assert (products / 'goodss_layout.png').exists()
    layout = json.loads((products / 'goodss_layout.json').read_text())
    assert layout['field'] == 'goodss' and layout['coverage_area_arcmin2'] > 0


def test_expmap_footprint_is_the_science_pixels_not_the_array():
    """The MIRI exposure-map footprint leaves out what S_REGION and the
    region rectangles take in: the coronagraph fields, non-science pixels
    inside the imager and Lyot fields, and the edge margin."""
    from astropy.wcs import WCS
    from campfire_pipeline.miri import footprint

    dq = np.zeros(constants.FULL_SHAPE, np.uint32)
    dq[850:900, 100:160] = footprint.NON_SCIENCE        # the Lyot spot
    dq[400:500, 600:700] = 1                            # DO_NOT_USE alone: kept
    mask = footprint.science_mask(dq, 'FULL', rows=16, columns=0)
    assert not mask[500, 330] and not mask[300, 100]    # between / below the fields
    assert not mask[875, 130]                           # non-science in the Lyot
    assert mask[450, 650] and mask[800, 50]
    assert not mask[10, 600] and mask[30, 600]          # the edge margin
    assert footprint.edge_margin('rows=16, columns=2') == (16, 2)
    assert footprint.edge_margin(None) == (0, 0)

    # an exposure at 0.11"/pixel on a 0.5" map, the same orientation
    det = WCS(naxis=2)
    det.wcs.ctype = ['RA---TAN', 'DEC--TAN']
    det.wcs.crval = [53.1, -27.8]
    det.wcs.crpix = [516.5, 512.5]
    det.wcs.cdelt = [-0.11 / 3600, 0.11 / 3600]
    grid = WCS(naxis=2)
    grid.wcs.ctype = ['RA---TAN', 'DEC--TAN']
    grid.wcs.crval = [53.1, -27.8]
    grid.wcs.crpix = [150.5, 150.5]
    grid.wcs.cdelt = [-0.5 / 3600, 0.5 / 3600]
    cov = footprint.coverage(
        mask, lambda ra, dec: det.all_world2pix(ra, dec, 0),
        lambda x, y: det.all_pix2world(x, y, 0), grid, (300, 300))
    assert set(np.unique(cov)) == {0.0, 1.0}
    assert cov.sum() * 0.25 == pytest.approx(mask.sum() * 0.11 ** 2, rel=0.01)

    def cell(row, col):
        ra, dec = det.all_pix2world(col, row, 0)
        x, y = grid.all_world2pix(ra, dec, 0)
        return cov[int(np.rint(y)), int(np.rint(x))]
    assert cell(450, 650) == 1 and cell(800, 50) == 1
    assert cell(875, 130) == 0 and cell(300, 100) == 0

