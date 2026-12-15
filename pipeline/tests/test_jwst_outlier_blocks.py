"""The block outlier pass on a field's own grid, for JWST files
(``imaging/steps/outlier.py``, ``scope = "block"``).

A NIRCam or MIRI field is not on the Roman sky map, so the pass stacks on one
north-up grid at the detector's scale (``Field.outlier_grid``). What the Roman
tests hold for a projection region's grid has to hold here: an exposure's
flags do not depend on what a run was asked for, and it is flagged again only
when what it is compared with changes.
"""

import numpy as np
import pytest

from _align_gwcs import HAVE_PERSISTABLE_WCS
from test_jwst_chip import _CRVAL, _NAME, _write

pytestmark = pytest.mark.skipif(
    not HAVE_PERSISTABLE_WCS, reason="needs jwst + gwcs for a persistable WCS")

CFG = {'scope': 'block', 'snr': '5.0 4.0', 'scale': '1.2 0.7',
       'compare': 'all'}
SHIFTS = [(0.0, 0.0), (3.4, 1.7), (-2.6, 4.3), (5.2, -3.1)]
HIT = (20, 30)


class _Field:
    name = 'test'

    def __init__(self, root):
        self.root = root

    def filter_dir(self, filtname, work=False):
        return str(self.root / ('work' if work else 'prod'))


def _grid(scale=0.031):
    from campfire_pipeline.imaging.grid import TileGrid
    return TileGrid(crval=_CRVAL, crpix=(0.0, 0.0), shape=(1, 1),
                    rotation=0.0, pixel_scale=scale)


def _exposures(tmp_path, visit='043001', shifts=SHIFTS, seed=10, hit=HIT):
    from campfire_pipeline.imaging import flags

    tmp_path.mkdir(exist_ok=True)
    work = _Field(tmp_path).filter_dir('f444w', work=True)
    paths = []
    for n, shift in enumerate(shifts):
        name = (_NAME.replace('043001', visit)
                .replace('_00001_', f'_0000{n + 1}_'))
        path = _write(str(tmp_path / name), bad_variance=False, seed=seed + n,
                      shift=shift, hit=hit if n == 0 else None)
        flags.ensure(work, path)
        paths.append(path)
    return sorted(paths)


def _sregions(paths):
    from campfire_pipeline.imaging.exposure import open_chips

    out = []
    for chip in open_chips(paths, jwst=True):
        ny, nx = chip.shape
        ra, dec = chip.pixel_to_world(np.array([0, nx - 1, nx - 1, 0.]),
                                      np.array([0, 0, ny - 1, ny - 1.]))
        out.append('POLYGON ICRS ' + ' '.join(
            f'{a} {d}' for a, d in zip(np.asarray(ra), np.asarray(dec))))
    return out


def _planes(work, paths):
    from campfire_pipeline.imaging import flags
    return {p: flags.read_plane(work, p, 'OUT') > 0 for p in paths}


def test_the_pass_runs_on_a_field_grid(tmp_path):
    from campfire_pipeline.imaging.steps import outlier as step

    field = _Field(tmp_path)
    work = field.filter_dir('f444w', work=True)
    paths = _exposures(tmp_path, shifts=SHIFTS[:3])
    run = lambda targets: step.outlier_block_campfire(
        targets, paths, _sregions(paths), field, CFG, grid=_grid())

    assert run(paths) == paths
    found = _planes(work, paths)
    assert found[paths[0]][HIT] and found[paths[0]].sum() <= 3
    assert all(found[p].sum() <= 2 for p in paths[1:])
    assert run(paths) == []                       # compared with the same


def test_the_grid_is_part_of_what_flags_were_derived_from():
    from campfire_pipeline.imaging.grid import TileGrid
    from campfire_pipeline.imaging.steps.outlier import _comparison_digest

    tokens = ['a:1', 'b:2']
    moved = TileGrid(crval=(_CRVAL[0], _CRVAL[1] + 0.01), crpix=(0.0, 0.0),
                     shape=(1, 1), rotation=0.0, pixel_scale=0.031)
    digests = {_comparison_digest(tokens), _comparison_digest(tokens, _grid()),
               _comparison_digest(tokens, _grid(0.063)),
               _comparison_digest(tokens, moved)}
    assert len(digests) == 4
    assert _comparison_digest(tokens, _grid()) == _comparison_digest(
        reversed(tokens), _grid())


def test_flags_do_not_depend_on_what_was_asked_for(tmp_path):
    from campfire_pipeline.imaging.steps import outlier as step

    paths = _exposures(tmp_path / 'a', shifts=SHIFTS[:3])
    again = _exposures(tmp_path / 'b', shifts=SHIFTS[:3])
    one, two = _Field(tmp_path / 'a'), _Field(tmp_path / 'b')
    step.outlier_block_campfire(paths, paths, _sregions(paths), one, CFG,
                                grid=_grid())
    for asked in (again[:1], again[1:]):          # in two runs
        assert step.outlier_block_campfire(
            asked, again, _sregions(again), two, CFG, grid=_grid()) == asked
    a = _planes(one.filter_dir('f444w', work=True), paths)
    b = _planes(two.filter_dir('f444w', work=True), again)
    for p, q in zip(paths, again):
        np.testing.assert_array_equal(a[p], b[q])


def test_a_new_overlapping_exposure_flags_its_neighbours_again(tmp_path):
    from campfire_pipeline.imaging import flags
    from campfire_pipeline.imaging.steps import outlier as step

    field = _Field(tmp_path)
    work = field.filter_dir('f444w', work=True)
    paths = _exposures(tmp_path, shifts=SHIFTS[:2])
    far = _exposures(tmp_path, visit='044001', hit=None, seed=30,
                     shifts=[(900.0, 0.0), (903.4, 1.7)])
    every = sorted(paths + far)
    run = lambda files: step.outlier_block_campfire(
        files, files, _sregions(files), field, CFG, grid=_grid())
    assert run(every) == every
    ids = {p: flags.identity(work, p) for p in far}

    new = _write(str(tmp_path / _NAME.replace('_00001_', '_00009_')),
                 bad_variance=False, seed=50, shift=(1.3, -2.2))
    flags.ensure(work, new)
    assert run(sorted(every + [new])) == sorted(paths + [new])
    assert {p: flags.identity(work, p) for p in far} == ids


@pytest.mark.parametrize('compare, n', [
    ('all', 4), ('program', 4), ('observation', 4), ('visit', 2)])
def test_compare_sets_what_an_exposure_is_compared_with(tmp_path, compare, n):
    from campfire_pipeline.imaging.steps import outlier as step

    paths = (_exposures(tmp_path, shifts=SHIFTS[:2], hit=None)
             + _exposures(tmp_path, visit='043002', shifts=SHIFTS[2:],
                          hit=None))
    sets, _ = step.block_comparison_sets(paths, _sregions(paths), compare,
                                         _grid())
    assert all(len(sets[p]) == n for p in paths)
    assert sets[paths[0]] == paths[:n]


def test_comparison_groups_from_names():
    from campfire_pipeline.imaging.steps.outlier import comparison_group

    jw = '/x/jw01727043001_02101_00001_nrcalong.fits'
    ro = '/x/r0109601001001002004_0001_wfi01.fits'
    assert [comparison_group(jw, c) for c in
            ('all', 'program', 'observation', 'visit')] == [
        'all', '01727', 'jw01727043', 'jw01727043001']
    assert [comparison_group(ro, c) for c in
            ('program', 'observation', 'visit')] == [
        '01096', 'r0109601001001002', 'r0109601001001002004']
    with pytest.raises(ValueError, match='compare must be one of'):
        comparison_group(jw, 'epoch')


def test_each_instrument_s_outlier_grid():
    from campfire_pipeline.miri.field import MiriField
    from campfire_pipeline.nircam.field import Field
    from campfire_pipeline.roman.field import RomanField

    kw = dict(name='t', filters=[], files=[], tangent_point=_CRVAL, tiles={})
    grid = Field(**kw).outlier_grid('f444w')
    assert (grid.pixel_scale, grid.rotation, tuple(grid.crval)) == (
        0.063, 0.0, _CRVAL)
    assert Field(**kw).outlier_grid('f200w').pixel_scale == 0.031
    assert MiriField(**kw).outlier_grid('f770w').pixel_scale == 0.11
    assert RomanField(**kw).outlier_grid('f158') is None


# -- the noise the test counts in ---------------------------------------------

def test_noise_scale_is_the_measured_scatter_over_the_stated():
    from campfire_pipeline.imaging.outlier import noise_scale

    rng = np.random.default_rng(1)
    yy, xx = np.mgrid[:200, :200]
    sky = rng.normal(scale=0.8, size=(200, 200))
    sky += 0.01 * xx                                  # a slope on the sky
    sky += 40 * np.exp(-((xx - 60) ** 2 + (yy - 90) ** 2) / 18.0)  # a source
    good = np.ones(sky.shape, bool)
    good[::17] = False
    stated = np.ones(sky.shape, 'f4')                 # says sigma = 1
    assert noise_scale(sky, stated, good) == pytest.approx(0.8, rel=0.03)
    assert noise_scale(sky, 4 * stated, good) == pytest.approx(0.4, rel=0.03)
    # too little to measure on: the stated noise stands
    assert noise_scale(sky[:20, :20], stated[:20, :20], good[:20, :20]) == 1.0
    assert noise_scale(sky, stated, np.zeros(sky.shape, bool)) == 1.0


def test_the_test_counts_in_measured_sigma():
    """The background variance handed to the test is the chip's measured
    one, whatever its variance arrays state; the source term keeps the
    stated excess."""
    from campfire_pipeline.imaging.outlier import _noise_terms

    rng = np.random.default_rng(2)
    data = rng.normal(scale=2.0, size=(120, 120)).astype('f4')
    for stated in (1.0, 4.0, 9.0):
        prep = {'data': data,
                'weight': np.full(data.shape, 1.0 / stated, 'f4'),
                'var_total': np.full(data.shape, stated + 0.5, 'f4')}
        good, var_bg, _, factor = _noise_terms(prep)
        assert good.all()
        assert float(np.median(var_bg)) == pytest.approx(4.0, rel=0.06)
        assert factor == pytest.approx(2.0 / np.sqrt(stated), rel=0.03)


# -- growing large regions, and the plot --------------------------------------

def test_the_pass_grows_large_regions_and_draws_the_exposure(tmp_path):
    """``grow_large_regions`` runs on each exposure after its test, as in
    the per-visit pass: the wings the test left around a large flagged
    region are flagged too, and ``CFP_OUT`` says what was grown."""
    from astropy.io import fits

    from campfire_pipeline.imaging import flags
    from campfire_pipeline.imaging.steps import outlier as step

    field = _Field(tmp_path)
    work = field.filter_dir('f444w', work=True)
    paths = _exposures(tmp_path, shifts=SHIFTS[:3], hit=None)
    yy, xx = np.mgrid[:48, :64]
    r = np.hypot(yy - 24, xx - 32)
    with fits.open(paths[0], mode='update') as hdul:  # a glint and its wings
        hdul['SCI'].data += np.where(r < 3.5, 60.0, 0.0).astype('f4')
        hdul['SCI'].data += np.where((r >= 3.5) & (r < 6.5), 2.5,
                                     0.0).astype('f4')
    flags.ensure(work, paths[0])
    cfg = dict(CFG, grow_large_regions=True, grow_min_area=20,
               grow_edge_buffer=0, grow_deblend=False, plot=True)

    plain = _Field(tmp_path / 'plain')
    for p in paths:
        flags.ensure(plain.filter_dir('f444w', work=True), p)
    step.outlier_block_campfire(paths, paths, _sregions(paths), plain, CFG,
                                grid=_grid())
    step.outlier_block_campfire(paths, paths, _sregions(paths), field, cfg,
                                grid=_grid())

    before = flags.read_plane(plain.filter_dir('f444w', work=True),
                              paths[0], 'OUT') > 0
    after = flags.read_plane(work, paths[0], 'OUT') > 0
    core, wings = r < 3.5, (r >= 3.5) & (r < 6.5)
    assert before[core].mean() > 0.9 and before[wings].mean() < 0.3
    assert after[core].mean() > 0.9 and after[wings].mean() > 0.9
    assert (after | ~before).all()                    # growth only adds
    stamp = flags.read_header(work, paths[0])['CFP_OUT']
    assert stamp.startswith('grow_large_regions: 1 regions, +')
    assert flags.read_header(work, paths[1])['CFP_OUT'] == \
        'grow_large_regions: 0 regions, +0 px'
    name = paths[0].rsplit('/', 1)[-1].removesuffix('.fits')
    assert (tmp_path / 'work' / f'{name}_outlier.pdf').exists()
    assert not (tmp_path / 'plain' / 'work' / f'{name}_outlier.pdf').exists()


# -- stars that moved -----------------------------------------------------------

def _stars(pm_mas_yr):
    """One catalog star at the tangent point, epoch 2023.0 (the exposures'
    date), with a proper motion in declination."""
    from astropy.table import Table
    return Table({'RA': [_CRVAL[0]], 'DEC': [_CRVAL[1]],
                  'pmra': [0.0], 'pmdec': [float(pm_mas_yr)],
                  'ref_epoch': [2023.0]})


def test_star_protection_is_gated_on_motion(tmp_path):
    from campfire_pipeline.imaging.exposure import open_chips
    from campfire_pipeline.imaging.outlier import (protection_mask,
                                                   star_protection)

    paths = _exposures(tmp_path, shifts=SHIFTS[:2], hit=None)
    chips = open_chips(paths, jwst=True)
    native = float(np.sqrt(chips[0].pixel_area_arcsec2))
    start = chips[0].mid_mjd
    years = {chips[0].key: start, chips[1].key: start + 3 * 365.25}
    days = {chips[0].key: start, chips[1].key: start + 2.0}

    # 100 mas/yr over three years is several pixels: protected in both
    circles, info = star_protection(chips, _stars(100.0), years, radius=0.2)
    assert (info['n_stars'], info['n_protected']) == (1, 1)
    assert set(circles) == {c.key for c in chips}
    for chip in chips:
        xs, ys, r = circles[chip.key]
        assert r == pytest.approx(0.2 / native)
        mask = protection_mask(chip.shape, circles[chip.key])
        assert mask.sum() == pytest.approx(np.pi * r * r, rel=0.25)
        assert mask[int(round(ys[0])), int(round(xs[0]))]
        ra, dec = chip.pixel_to_world(xs, ys)        # the star, on that date
        moved = (float(dec[0]) - _CRVAL[1]) * 3600.0
        assert moved == pytest.approx(
            0.1 * (years[chip.key] - start) / 365.25, abs=0.002)
    # the same star over two days, or a slow one over years: nothing
    assert star_protection(chips, _stars(100.0), days)[0] == {}
    assert star_protection(chips, _stars(0.5), years)[0] == {}
    # circles only for the chips asked for; the other still dates the star
    only, info = star_protection(chips, _stars(100.0), years,
                                 circles_for=[chips[0].key])
    assert set(only) == {chips[0].key} and info['n_protected'] == 1


def test_the_pass_leaves_a_protected_star_alone(tmp_path, monkeypatch):
    """A hit inside the circle of a star that moved is not flagged; the
    catalog is part of what the flags were derived from."""
    from campfire_pipeline.imaging import flags
    from campfire_pipeline.imaging import jwstchip
    from campfire_pipeline.imaging.steps import outlier as step

    field = _Field(tmp_path)
    work = field.filter_dir('f444w', work=True)
    paths = _exposures(tmp_path, shifts=SHIFTS[:3], hit=(24, 32))
    # the last exposure three years on: the star at the center has moved
    opened = jwstchip.open_chip

    def dated(path, *args, **kwargs):
        chip = opened(path, *args, **kwargs)
        if path == paths[-1]:
            chip.mid_mjd += 3 * 365.25
        return chip
    monkeypatch.setattr(jwstchip, 'open_chip', dated)

    run = lambda **kw: step.outlier_block_campfire(
        paths, paths, _sregions(paths), field, CFG, grid=_grid(), **kw)
    assert run() == paths
    assert flags.read_plane(work, paths[0], 'OUT')[24, 32] > 0
    assert run() == []
    assert run(stars=_stars(100.0), stars_hash='aaaa') == paths
    assert flags.read_plane(work, paths[0], 'OUT')[24, 32] == 0
    assert run(stars=_stars(100.0), stars_hash='aaaa') == []
    assert run(stars=_stars(100.0), stars_hash='bbbb') == paths   # new catalog
    # turned off: the hit is flagged again
    off = dict(CFG, protect_stars=False)
    assert step.outlier_block_campfire(
        paths, paths, _sregions(paths), field, off, grid=_grid(),
        stars=_stars(100.0), stars_hash='bbbb') == paths
    assert flags.read_plane(work, paths[0], 'OUT')[24, 32] > 0


def test_growth_does_not_reach_into_a_protected_star(tmp_path, monkeypatch):
    from astropy.io import fits
    from astropy.table import Table

    from campfire_pipeline.imaging import flags
    from campfire_pipeline.imaging import jwstchip
    from campfire_pipeline.imaging.exposure import open_chips
    from campfire_pipeline.imaging.steps import outlier as step

    field = _Field(tmp_path)
    work = field.filter_dir('f444w', work=True)
    paths = _exposures(tmp_path, shifts=SHIFTS[:3], hit=None)
    yy, xx = np.mgrid[:48, :64]
    r = np.hypot(yy - 24, xx - 32)
    with fits.open(paths[0], mode='update') as hdul:  # a glint and its wings
        hdul['SCI'].data += np.where(r < 3.5, 60.0, 0.0).astype('f4')
        hdul['SCI'].data += np.where((r >= 3.5) & (r < 6.5), 2.5,
                                     0.0).astype('f4')
    flags.ensure(work, paths[0])
    # a star in the wings, five pixels from the glint, that has moved
    chip = open_chips(paths[:1], jwst=True)[0]
    ra, dec = chip.pixel_to_world(np.array([37.0]), np.array([24.0]))
    stars = Table({'RA': [float(ra[0])], 'DEC': [float(dec[0])],
                   'pmra': [0.0], 'pmdec': [100.0],
                   'ref_epoch': [2000.0 + (chip.mid_mjd - 51544.5) / 365.25]})
    opened = jwstchip.open_chip

    def dated(path, *args, **kwargs):
        c = opened(path, *args, **kwargs)
        if path == paths[-1]:
            c.mid_mjd += 3 * 365.25
        return c
    monkeypatch.setattr(jwstchip, 'open_chip', dated)

    cfg = dict(CFG, grow_large_regions=True, grow_min_area=20,
               grow_edge_buffer=0, grow_deblend=False, protect_radius=0.1)
    step.outlier_block_campfire(paths, paths, _sregions(paths), field, cfg,
                                grid=_grid(), stars=stars, stars_hash='a')
    out = flags.read_plane(work, paths[0], 'OUT') > 0
    star = np.hypot(yy - 24, xx - 37) <= 0.1 / np.sqrt(chip.pixel_area_arcsec2)
    wings = (r >= 3.5) & (r < 6.5)
    assert star.sum() >= 5 and (star & wings).sum() == star.sum()
    assert not out[star].any()                       # left alone
    assert out[wings & ~star].mean() > 0.9           # the rest is grown
