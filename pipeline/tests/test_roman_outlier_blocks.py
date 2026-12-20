"""The outlier pass in blocks of a region's grid (``scope = "block"``): a
chip's flags follow from the chip and the chips that overlap it, whatever
the pass that made them, and nothing is flagged again without a reason."""

import os
import shutil

import numpy as np
import pytest

from campfire_pipeline.imaging import flags, outlier, skycells
from campfire_pipeline.imaging.exposure import open_detectors
from campfire_pipeline.imaging.steps import outlier as step

from test_roman import tan_gwcs, write_exposure

REGION = '149p03'
SNR, SCALE = (5.0, 4.0), (1.2, 0.7)


def _exposures(directory, offsets, seed=7, ray=None, first=1):
    """One small exposure per offset (pixels) about the region's tangent
    point; *ray* = (index, y, x) puts a cosmic ray on one of them."""
    os.makedirs(directory, exist_ok=True)
    rng = np.random.default_rng(seed)
    ra0, dec0 = skycells.region_tangent_point(REGION)
    paths = []
    for i, (dx, dy) in enumerate(offsets):
        sci = 1.0 + rng.normal(0, 0.02, (96, 96))
        if ray and ray[0] == i:
            sci[ray[1], ray[2]] += 3.0
        paths.append(write_exposure(
            directory, first + i, 'wfi07', sci, sigma=0.02,
            wcs=tan_gwcs(ra=ra0, dec=dec0, crpix=(48.0 + dx, 48.0 + dy),
                         shape=(96, 96))))
    return paths


# two clumps of dithers that overlap each other by a third
LEFT = [(0, 0), (2.3, -1.7), (-3.1, 2.2)]
RIGHT = [(-60, 1.5), (-62.4, -2.1), (-58.2, 3.3)]


def _chips(paths, flags_dir):
    for p in paths:
        flags.ensure(flags_dir, p)
    chips = open_detectors(sorted(paths), flags_dir=flags_dir)
    for c in chips:
        c.flag_planes = ('BPIX',)
    return chips


def _planes(flags_dir, paths):
    return [flags.read_plane(flags_dir, p, 'OUT') for p in sorted(paths)]


def test_the_binned_region_grid_nests_in_the_cells():
    fine = skycells.region_grid(REGION)
    coarse = skycells.region_grid(REGION, binning=2)
    assert coarse.pixel_scale == pytest.approx(0.11)
    # coarse pixel 0 holds fine pixels 0 and 1: its centre is fine 0.5
    ra, dec = coarse.pixel_to_world(np.array([0.0, 10.0]), np.array([0.0, 7.0]))
    x, y = fine.world_to_pixel(ra, dec)
    assert np.allclose(x, [0.5, 20.5], atol=1e-6)
    assert np.allclose(y, [0.5, 14.5], atol=1e-6)
    ra0, dec0 = skycells.region_tangent_point(REGION)
    assert skycells.region_at(ra0, dec0) == REGION


def test_flags_do_not_depend_on_the_pass(tmp_path):
    paths = _exposures(tmp_path / 'f087', LEFT + RIGHT, ray=(1, 40, 50))
    left, right = sorted(paths)[:3], sorted(paths)[3:]
    grid = skycells.region_grid(REGION, binning=2)
    kw = dict(snr=SNR, scale=SCALE)

    one = str(tmp_path / 'one')
    got = outlier.flag_detectors_block(_chips(paths, one), paths, one, grid, **kw)
    assert set(got) == set(paths)
    ray = flags.read_plane(one, sorted(paths)[1], 'OUT')
    assert ray[40, 50] != 0 and (ray != 0).sum() < 30

    two = str(tmp_path / 'two')
    chips = _chips(paths, two)
    outlier.flag_detectors_block(chips, right, two, grid, **kw)
    outlier.flag_detectors_block(chips, left, two, grid, **kw)
    for a, b in zip(_planes(one, paths), _planes(two, paths)):
        assert np.array_equal(a, b)


def test_flagging_again_changes_nothing(tmp_path):
    paths = _exposures(tmp_path / 'f087', LEFT, ray=(0, 30, 30))
    work = str(tmp_path / 'work')
    grid = skycells.region_grid(REGION, binning=2)
    chips = _chips(paths, work)
    first = outlier.flag_detectors_block(chips, paths, work, grid, snr=SNR,
                                     scale=SCALE)
    assert all(changed for _, changed in first.values())
    ids = [flags.identity(work, p) for p in paths]
    again = outlier.flag_detectors_block(chips, paths, work, grid, snr=SNR,
                                     scale=SCALE,
                                     cards={paths[0]: {'OUTSET': 'x'}})
    assert not any(changed for _, changed in again.values())
    assert [flags.identity(work, p) for p in paths] == ids   # no mosaic rebuilt
    assert flags.read_header(work, paths[0])['OUTSET'] == 'x'
    # earlier flags are not added to: a plane holds only what this pass found
    plane = flags.read_plane(work, paths[0], 'OUT')
    stale = plane.copy()
    stale[5, 5] = 5
    flags.write_plane(work, paths[0], 'OUT', stale, 'old')
    outlier.flag_detectors_block(chips, paths, work, grid, snr=SNR, scale=SCALE)
    assert np.array_equal(flags.read_plane(work, paths[0], 'OUT'), plane)


class _Field:
    name = 'f'

    def __init__(self, root):
        self.root = root

    def filter_dir(self, filtname, work=False):
        return str(self.root / ('work' if work else 'prod'))


def _sregions(paths):
    out = []
    for c in open_detectors(paths):
        ra, dec = c.pixel_to_world(np.array([0, 95, 95, 0.]),
                                   np.array([0, 0, 95, 95.]))
        out.append('POLYGON ICRS ' + ' '.join(
            f'{a} {d}' for a, d in zip(np.asarray(ra), np.asarray(dec))))
    return out


CFG = {'snr': '5.0 4.0', 'scale': '1.2 0.7'}


def test_an_exposure_is_flagged_again_only_when_its_neighbours_change(tmp_path):
    field = _Field(tmp_path)
    work = field.filter_dir('f087', work=True)
    far = [(400, 0), (402.3, -1.7), (397.9, 2.2)]          # no overlap with LEFT
    paths = sorted(_exposures(tmp_path / 'f087', LEFT + far))
    near, away = paths[:3], paths[3:]
    for p in paths:
        flags.ensure(work, p)
    sets, _ = step.block_comparison_sets(paths, _sregions(paths))
    assert sets[near[0]] == near and sets[away[0]] == away

    run = lambda targets, files: step.outlier_block_campfire(
        targets, files, _sregions(files), field, CFG)
    assert run(paths, paths) == paths
    assert all(flags.has_step(work, p, 'CFP_OUT') for p in paths)
    assert not os.path.exists(field.filter_dir('f087'))     # no manifests
    assert run(paths, paths) == []

    # asked for a part of the field: the same comparison sets, nothing to do
    assert run(near, paths) == []

    # a new exposure on the first clump: that clump only
    new = _exposures(tmp_path / 'f087', [(1.1, 1.3)], seed=9, first=7)
    flags.ensure(work, new[0])
    every = sorted(paths + new)
    ids = {p: flags.identity(work, p) for p in away}
    assert run(every, every) == sorted(near + new)
    assert {p: flags.identity(work, p) for p in away} == ids

    # one exposure's content changes: its neighbours follow
    shutil.copy(near[0], str(tmp_path / 'keep.fits'))
    _exposures(tmp_path / 'f087', LEFT[:1], seed=21)        # rewrites near[0]
    flags.ensure(work, near[0])
    assert run(every, every) == sorted(near + new)


def test_passes_share_single_drizzles_and_flag_the_same(tmp_path, monkeypatch):
    paths = _exposures(tmp_path / 'f087', LEFT + RIGHT, ray=(1, 40, 50))
    left, right = sorted(paths)[:3], sorted(paths)[3:]
    grid = skycells.region_grid(REGION, binning=2)
    kw = dict(snr=SNR, scale=SCALE)

    made = []
    single = outlier._drizzle_single_window
    monkeypatch.setattr(
        outlier, '_drizzle_single_window',
        lambda chip, *a, **k: made.append(chip.path) or single(chip, *a, **k))

    apart = str(tmp_path / 'apart')
    chips = _chips(paths, apart)
    outlier.flag_detectors_block(chips, right, apart, grid, **kw)
    outlier.flag_detectors_block(chips, left, apart, grid, **kw)
    assert len(made) == 12

    del made[:]
    shared = str(tmp_path / 'shared')
    chips = _chips(paths, shared)
    store = outlier.SingleStore(str(tmp_path))
    outlier.flag_detectors_block(chips, right, shared, grid, store=store,
                             scope=REGION, keep=left, **kw)
    # the pass kept what the next one needs, and nothing else
    assert len(os.listdir(store.directory)) == 3
    outlier.flag_detectors_block(chips, left, shared, grid, store=store,
                             scope=REGION, **kw)
    assert sorted(made) == sorted(paths + right) and store.reused == 3
    assert os.listdir(store.directory) == []
    # another region's grid shares nothing
    assert store.get('other', chips[0]) is None
    store.close()
    assert not os.path.exists(store.directory)
    for a, b in zip(_planes(apart, paths), _planes(shared, paths)):
        assert np.array_equal(a, b)


def test_a_star_that_moved_is_left_alone(tmp_path, monkeypatch):
    """Star protection on Roman exposures, through the block driver: a ray
    inside the circle of a catalog star that moved between the exposures is
    not flagged, and the catalog is part of what the flags came from."""
    from astropy.table import Table

    from campfire_pipeline.roman import exposure as roman_exposure

    field = _Field(tmp_path)
    work = field.filter_dir('f087', work=True)
    paths = sorted(_exposures(tmp_path / 'f087', LEFT, ray=(0, 40, 50)))
    for p in paths:
        flags.ensure(work, p)
    # the star sits on the ray; the last exposure is three years later
    first = open_detectors(paths[:1])[0]
    ra, dec = first.pixel_to_world(np.array([50.0]), np.array([40.0]))
    opened = roman_exposure.open_detector

    def dated(path, *args, **kwargs):
        chip = opened(path, *args, **kwargs)
        chip.mid_mjd = 61000.0 + (3 * 365.25 if path == paths[-1] else 0.0)
        return chip
    monkeypatch.setattr(roman_exposure, 'open_detector', dated)
    year = 2000.0 + (61000.0 - 51544.5) / 365.25
    stars = Table({'RA': [float(ra[0])], 'DEC': [float(dec[0])],
                   'pmra': [0.0], 'pmdec': [100.0], 'ref_epoch': [year]})

    run = lambda **kw: step.outlier_block_campfire(
        paths, paths, _sregions(paths), field, CFG, **kw)
    assert run() == paths
    assert flags.read_plane(work, paths[0], 'OUT')[40, 50] > 0
    assert run(stars=stars, stars_hash='aaaa') == paths
    assert flags.read_plane(work, paths[0], 'OUT')[40, 50] == 0
    assert run(stars=stars, stars_hash='aaaa') == []
    still = dict(CFG, protect_stars=False)
    assert step.outlier_block_campfire(
        paths, paths, _sregions(paths), field, still,
        stars=stars, stars_hash='aaaa') == paths
    assert flags.read_plane(work, paths[0], 'OUT')[40, 50] > 0


def test_a_roman_field_names_its_align_catalog(tmp_path):
    from campfire_pipeline.roman.field import RomanField

    field = RomanField.__new__(RomanField)
    field.name, field.refcat_dir = 'a3128', str(tmp_path)
    with pytest.raises(FileNotFoundError):
        field.align_catalog({})
    default = tmp_path / 'a3128_gaia_dr4.ecsv'
    default.write_text('')
    assert field.align_catalog({}) == str(default)
    named = tmp_path / 'mine.ecsv'
    named.write_text('')
    assert field.align_catalog({'reference': 'mine.ecsv'}) == str(named)
