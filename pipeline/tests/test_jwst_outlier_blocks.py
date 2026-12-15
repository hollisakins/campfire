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
