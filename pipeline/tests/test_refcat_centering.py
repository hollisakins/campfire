"""Tests for the centering of detections beside a brighter neighbor
(``imaging/refcat/extract.py::sep_extract_sources``), shared by the
reference-catalog build and align's per-exposure detector."""

import numpy as np
import pytest
from scipy.spatial import cKDTree

from campfire_pipeline.imaging.refcat import extract
from campfire_pipeline.imaging.refcat.extract import sep_extract_sources


def _image(sources, size=500, seed=0):
    """Gaussian ``(x, y, flux, sigma)`` sources on unit noise, each drawn on a
    stamp of +-6 sigma."""
    img = np.random.default_rng(seed).normal(0, 1, (size, size))
    for x, y, flux, s in sources:
        r = int(np.ceil(6 * s))
        x0, y0 = max(int(x) - r, 0), max(int(y) - r, 0)
        yy, xx = np.ogrid[y0:min(int(y) + r + 1, size), x0:min(int(x) + r + 1, size)]
        img[y0:y0 + len(yy), x0:x0 + xx.shape[1]] += (
            flux / (2 * np.pi * s ** 2)
            * np.exp(-0.5 * ((xx - x) ** 2 + (yy - y) ** 2) / s ** 2))
    return img


def _extract(img, centroid_sigma):
    cat = sep_extract_sources(img, np.ones_like(img), centroid_sigma=centroid_sigma)
    return np.column_stack([cat['x'], cat['y']]), np.asarray(cat['flux'])


def _pairs(rng, separations=(8.0, 13.0)):
    """Bright sources on a grid, each with a neighbor 1-3 mag fainter."""
    bright, faint = [], []
    for x in np.arange(50, 460, 50.0):
        for y in np.arange(50, 460, 50.0):
            d, a = rng.uniform(*separations), rng.uniform(0, 2 * np.pi)
            f = 10 ** rng.uniform(3.6, 4.4)
            bright.append((x, y, f, 2.1))
            faint.append((x + d * np.cos(a), y + d * np.sin(a),
                          f * 10 ** (-0.4 * rng.uniform(1, 3)), 2.1))
    return np.array(bright), np.array(faint)


@pytest.mark.parametrize('centroid_sigma', [None, 1.5, 3.1])
def test_a_faint_source_keeps_its_own_position(centroid_sigma):
    bright, faint = _pairs(np.random.default_rng(3))
    pos, _ = _extract(_image([*bright, *faint]), centroid_sigma)
    # the neighbors are detected on their own, and no two rows share a position
    assert len(pos) > 1.8 * len(bright)
    assert not cKDTree(pos).query_pairs(1.0)
    # each true source has a detection at its own peak
    off = cKDTree(pos).query(faint[:, :2])[0]
    found = off < 4.0
    assert found.mean() > 0.8
    assert np.median(off[found]) < 0.5
    assert np.median(cKDTree(pos).query(bright[:, :2])[0]) < 0.2


def test_only_sources_taken_away_from_their_peak_change(monkeypatch):
    """The rule moves nothing else: same rows, same fluxes, and the same
    positions but for the ones that had landed on a neighbor."""
    bright, faint = _pairs(np.random.default_rng(3))
    img = _image([*bright, *faint])
    pos, flux = _extract(img, 3.1)

    def anywhere(x, y, x_before, y_before, detections, limit=np.inf):
        ok = np.hypot(x - x_before, y - y_before) < limit
        return np.where(ok, x, x_before), np.where(ok, y, y_before)
    monkeypatch.setattr(extract, '_own_positions', anywhere)
    old, old_flux = _extract(img, 3.1)

    assert np.array_equal(flux, old_flux)
    collapsed = {i for pair in cKDTree(old).query_pairs(0.05) for i in pair}
    assert len(collapsed) > 20
    moved = np.flatnonzero(np.any(pos != old, axis=1))
    assert 0 < len(moved) < len(pos) / 2
    # what moved had left its own detection for the neighbor's
    assert np.median(np.hypot(*(pos - old)[moved].T)) > 3.0


def test_a_lopsided_source_is_still_centered_on_its_core():
    """A core at the edge of a wide disk: the detection's own barycenter is
    pixels from the core, and centering must cross that distance."""
    grid = np.arange(60, 450, 60.0)
    cores = [(x, y, 1500.0, 2.1) for x in grid for y in grid]
    disks = [(x + 6.0, y, 4000.0, 7.0) for x, y, *_ in cores]
    img = _image([*cores, *disks])
    cores = np.array(cores)[:, :2]
    wide, _ = _extract(img, None)
    pos, _ = _extract(img, 3.1)
    assert np.median(cKDTree(wide).query(cores)[0]) > 1.0
    assert np.median(cKDTree(pos).query(cores)[0]) < 0.8


def test_two_equal_sources_do_not_meet_in_the_middle():
    """Barely resolved and equally bright, both windows settle between them."""
    grid = np.arange(60, 450, 60.0)
    pairs = [(x + s * 3.05, y, 6000.0, 2.1) for x in grid for y in grid
             for s in (-1, 1)]
    pos, _ = _extract(_image(pairs), 3.1)
    assert len(pos) == len(pairs)
    assert not cKDTree(pos).query_pairs(2.0)


def test_own_positions():
    detections = np.array([[10.0, 10.0], [20.0, 10.0], [50.0, 50.0], [80.0, 80.0]])
    x0, y0 = detections.T
    # stays; halfway to its neighbor; moves far, alone; lost
    x, y = np.array([10.4, 15.0, 57.0, np.nan]), np.array([10.0, 10.0, 50.0, 80.0])
    gx, gy = extract._own_positions(x, y, x0, y0, detections)
    assert gx.tolist() == [10.4, 20.0, 57.0, 80.0] and gy.tolist() == y0.tolist()
    gx, _ = extract._own_positions(x, y, x0, y0, detections, limit=5.0)
    assert gx.tolist() == [10.4, 20.0, 50.0, 80.0]
    # a source that is the only one of its image
    gx, gy = extract._own_positions(x[:1], y[:1], x0[:1], y0[:1], detections[:1])
    assert (gx[0], gy[0]) == (10.4, 10.0)
