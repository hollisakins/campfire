"""Fixed-slit nodding with sub-pixel dithers groups one exposure per nod per point.

GO 2426 observes each target in S400A1 with 2-POINT-NOD and a 4-point
sub-pixel pattern: 8 exposures, positions 1-4 in nod A and 5-8 in nod B
(nod-major). Each sub-pixel point pairs its two nods as mutual background.
"""

import numpy as np
import pytest
from astropy.table import Table

from campfire_pipeline.nirspec.observation import Observation


def _files(n_total=8, n_subpx=4, detectors=('nrs1', 'nrs2')):
    rows = []
    for det in detectors:
        for pos in range(1, n_total + 1):
            rows.append(dict(
                source_id=1, obs='001', config='03102', root='jw02426001001_03102',
                dither_pattern_type='2-POINT-NOD', nod_type='NONE',
                subpixel_dither_points=n_subpx, total_dither_points=n_total,
                dither_position=pos, detector=det,
            ))
    return Table(rows=rows)


def test_each_subpixel_point_pairs_its_two_nods():
    g = Observation.group_files(_files())
    for det in ('nrs1', 'nrs2'):
        d = g[g['detector'] == det]
        assert sorted(np.unique(d['subpx_dither'])) == [1, 2, 3, 4]
        for subpx in range(1, 5):
            positions = sorted(d['dither_position'][d['subpx_dither'] == subpx])
            assert positions == [subpx, subpx + 4]
        # one background group per (sub-pixel point, detector), of two exposures
        groups = [sorted(d['dither_position'][d['bkg_group'] == b]) for b in np.unique(d['bkg_group'])]
        assert sorted(groups) == [[1, 5], [2, 6], [3, 7], [4, 8]]
    assert len(np.unique(g['bkg_group'])) == 8
    assert len(np.unique(g['exp_group'])) == 4


def test_points_not_a_multiple_of_subpixel_points_refuse():
    with pytest.raises(NotImplementedError):
        Observation.group_files(_files(n_total=6, n_subpx=4))


def test_plain_nod_is_unchanged():
    g = Observation.group_files(_files(n_total=2, n_subpx=1))
    assert set(g['subpx_dither']) == {1}
    assert len(np.unique(g['bkg_group'])) == 2   # one per detector
