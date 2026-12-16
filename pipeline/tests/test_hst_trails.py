"""HST ``trails`` (``hst/steps/trails.py``): a satellite trail becomes a
polygon in the detector file's region file, which stays the reviewer's. The
STScI finder itself is stood in for."""

import os
import types

import numpy as np
import pytest
from astropy.io import fits

from campfire_pipeline.hst import constants
from campfire_pipeline.hst.steps import calibrate, trails
from test_hst_calibrate import _two_chip_file

CUTS = dict(min_snr=8.0, min_trail_length=100, grow=3)


def test_a_trail_band_ends_at_the_edges_of_the_chip():
    poly = np.array(trails.trail_polygon((10, 50), (90, 50), 4, (100, 200)))
    assert poly[:, 0].min() == -0.5 and poly[:, 0].max() == 199.5
    assert poly[:, 1].min() == 46 and poly[:, 1].max() == 54
    assert trails.trail_polygon((10, 500), (90, 500), 4, (100, 200)) is None
    assert trails.trail_polygon((10, 50), (10, 50), 4, (100, 200)) is None


def test_a_band_of_lost_time_is_a_trail_and_a_patch_is_not():
    lost = np.zeros((400, 400), bool)
    x = np.arange(400)
    y = np.rint(0.5 * x + 60).astype(int)
    for off in (-1, 0, 1):
        lost[y + off, x] = True
    lost[y[150:170], x[150:170]] = False       # interrupted over a source
    lost[300:330, 40:70] = True                # a cosmic-ray shower
    bands = trails.lost_time_bands(lost, bridge=2, min_length=300,
                                   min_share=0.7, max_rms=6.0)
    band, = bands
    assert band['share'] > 0.9 and band['length'] > 400
    assert band['theta'] == pytest.approx(np.degrees(np.arctan(0.5)), abs=1)
    assert band['half_width'] < 3


def _finder(rows):
    """What the step reads off the STScI finder: a table of candidates."""
    table = {k: [r[k] for r in rows] for k in rows[0]}
    return types.SimpleNamespace(source_list=_Table(table, len(rows)))


class _Table(dict):
    def __init__(self, columns, n):
        super().__init__(columns)
        self._n = n

    def __len__(self):
        return self._n


def test_only_a_strong_long_candidate_is_masked():
    row = dict(status=2, persistence=1.0, width=4.0, theta=0.0)
    finder = _finder([
        dict(row, snr=50.0, endpoints=[[0, 20], [99, 20]]),     # a trail
        dict(row, snr=5.0, endpoints=[[0, 40], [99, 40]]),      # too faint
        dict(row, snr=200.0, endpoints=[[0, 5], [8, 0]]),       # a corner chord
        dict(row, snr=50.0, endpoints=[[0, 60], [99, 60]], status=1),
    ])
    found = trails._finder_trails(finder, CUTS, 2, (200, 200))
    assert [t['accepted'] for t in found] == [True, False, False]
    # binned by 2: the line and its width are in detector pixels
    assert found[0]['width'] == 8 and found[0]['length'] == pytest.approx(198)
    ys = np.array(found[0]['polygon'])[:, 1]
    assert ys.min() == pytest.approx(40.5 - 7) and ys.max() == pytest.approx(
        40.5 + 7)


def test_the_region_file_stays_the_reviewers(tmp_path):
    reg = str(tmp_path / 'f814w' / 'jtest01aq_wfc2.reg')
    poly = [[0.0, 10.0], [50.0, 10.0], [50.0, 20.0], [0.0, 20.0]]
    assert trails.write_region_file(reg, [], 'acswfc') == 'none'
    assert trails.write_region_file(reg, [poly], 'acswfc') == 'written'
    text = open(reg).read()
    # image coordinates, 1-based, labeled
    assert 'polygon(1.00,11.00,51.00,11.00,51.00,21.00,1.00,21.00)' in text
    assert trails.LABEL in text and trails.is_unedited_trail_file(text)
    # its own unedited file is replaced, and removed when the trail is gone
    assert trails.write_region_file(reg, [poly, poly], 'acswfc') == 'written'
    assert trails.write_region_file(reg, [], 'acswfc') == 'removed'
    assert not os.path.exists(reg)
    # an edited file, or one drawn by hand, is left alone
    trails.write_region_file(reg, [poly], 'acswfc')
    edited = open(reg).read() + 'circle(5,5,2)\n'
    open(reg, 'w').write(edited)
    assert trails.write_region_file(reg, [poly], 'acswfc') == 'kept'
    assert trails.write_region_file(reg, [], 'acswfc') == 'none'
    assert open(reg).read() == edited


def test_the_step_writes_the_mask_and_stamps_the_file(tmp_path, monkeypatch):
    src = _two_chip_file(str(tmp_path / 'jtest01aq_flc.fits'))
    path = str(tmp_path / 'jtest01aq_wfc2.fits')
    calibrate.write_detectors(
        src, {1: path}, constants.ACS_WFC,
        header_updates={'CFINSTR': ('acswfc', 'token')})
    sci = fits.getdata(path, 'SCI')
    poly = [[0.0, 10.0], [50.0, 10.0], [50.0, 20.0], [0.0, 20.0]]
    calls = []

    def found(canonical, params, processes=2):
        calls.append(processes)
        return [dict(snr=40.0, persistence=1.0, width=6.0, theta=0.0,
                     length=120.0, accepted=True, polygon=poly,
                     source='image'),
                dict(snr=6.0, persistence=0.6, width=6.0, theta=30.0,
                     length=120.0, accepted=False, source='image')]

    monkeypatch.setattr(trails, 'detector_trails', found)
    reg = str(tmp_path / 'masks' / 'jtest01aq_wfc2.reg')
    out = trails.trails_step(path, reg, step_config={}, processes=4)
    assert len(out) == 2 and calls == [4]
    assert open(reg).read().count('polygon(') == 1
    with fits.open(path) as hdul:
        assert hdul[0].header['CFP_TRL'] == 'findsat n=1 reg=written'
        np.testing.assert_array_equal(hdul['SCI'].data, sci)
    # stamped: a second run does nothing
    assert trails.trails_step(path, reg, step_config={}) is None
    assert calls == [4]
