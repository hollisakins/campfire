"""MIRI super-background numerics and readout terms (no file I/O)."""

import numpy as np

from campfire_pipeline.miri import constants, readout, superbg


def _scene(n=24, shape=(96, 112), seed=0, pattern_amp=3.0, drift=None):
    """``n`` exposures of noise + a fixed detector pattern + a level each."""
    rng = np.random.default_rng(seed)
    pattern = pattern_amp * rng.normal(0, 1, shape)
    sci = rng.normal(0, 1, (n,) + shape) + pattern[None]
    if drift is not None:
        sci += drift
    sci += rng.uniform(50, 60, n)[:, None, None]
    return sci.astype(np.float32), pattern


def test_epoch_labels_split_on_gaps_in_any_order():
    mjd = np.array([10.0, 0.0, 0.1, 40.0, 10.2, 40.5])
    lab = superbg.epoch_labels(mjd, 5.0)
    assert lab.tolist() == [1, 0, 0, 2, 1, 2]


def test_donor_pools_small_epoch_borrows_everyone():
    epoch = np.array([0] * 12 + [1] * 3)
    pools, small = superbg.donor_pools(epoch, min_pool=12)
    assert not small[:12].any() and small[12:].all()
    assert len(pools[0]) == 12 and len(pools[13]) == 15


def test_template_removes_fixed_pattern_to_the_noise():
    sci, pattern = _scene()
    usable = np.ones(sci.shape, bool)
    out = superbg.build_templates(sci, usable, mjd=np.arange(len(sci)) * 0.01,
                                  visit=np.arange(len(sci)) // 4)
    assert out['cover'].all() and not out['small'].any()
    resid = sci - out['template'] - out['levels'][:, None, None]
    # a median of 23 unit-noise frames adds ~(1.2533/sqrt(23))^2 to the variance
    assert 1.0 < np.std(resid[0]) < 1.08
    assert np.std(sci[0] - out['levels'][0]) > 3.0


def test_template_leaves_out_the_exposure_itself():
    sci, _ = _scene()
    sci[5, 40:44, 50:54] += 500.0           # a source in exposure 5 only
    usable = np.ones(sci.shape, bool)       # deliberately unmasked
    out = superbg.build_templates(sci, usable, mjd=np.zeros(len(sci)),
                                  visit=np.arange(len(sci)) // 4)
    resid = sci[5] - out['template'][5] - out['levels'][5]
    assert resid[40:44, 50:54].mean() > 490.0


def test_masked_pixels_do_not_enter_and_uncovered_pixels_are_reported():
    sci, _ = _scene()
    usable = np.ones(sci.shape, bool)
    usable[:, 10, 10] = False               # masked in every exposure
    out = superbg.build_templates(sci, usable, mjd=np.zeros(len(sci)),
                                  visit=np.arange(len(sci)) // 4)
    assert not out['cover'][:, 10, 10].any()
    assert np.all(out['template'][:, 10, 10] == 0)
    assert out['cover'][:, 11, 11].all()


def test_epochs_do_not_share_a_template():
    rng = np.random.default_rng(3)
    n, shape = 28, (96, 112)
    p0 = 3.0 * rng.normal(0, 1, shape)
    p1 = 3.0 * rng.normal(0, 1, shape)
    sci = rng.normal(0, 1, (n,) + shape)
    sci[:14] += p0
    sci[14:] += p1
    mjd = np.r_[np.zeros(14), np.full(14, 30.0)]
    out = superbg.build_templates(sci.astype(np.float32),
                                  np.ones(sci.shape, bool), mjd=mjd,
                                  visit=np.arange(n) // 4, min_pool=12)
    assert set(out['epoch'][:14]) != set(out['epoch'][14:])
    for i in (0, 20):
        assert np.std(sci[i] - out['template'][i]) < 1.12


def test_two_scale_recovers_a_visit_pattern():
    rng = np.random.default_rng(4)
    n, shape = 24, (96, 112)
    visit = np.arange(n) // 4
    fixed = 3.0 * rng.normal(0, 1, shape)
    per_visit = {v: 2.0 * rng.normal(0, 1, shape) for v in set(visit)}
    sci = rng.normal(0, 1, (n,) + shape) + fixed[None]
    for i in range(n):
        sci[i] += per_visit[visit[i]]
    sci = sci.astype(np.float32)
    usable = np.ones(sci.shape, bool)
    kw = dict(mjd=np.zeros(n), visit=visit)
    one = superbg.build_templates(sci, usable, **kw)
    two = superbg.build_templates(sci, usable, two_scale=True, highpass_size=9,
                                  **kw)
    assert two['two_scale'].all() and not one['two_scale'].any()
    s_one = np.std(sci[0] - one['template'][0])
    s_two = np.std(sci[0] - two['template'][0])
    assert s_one > 2.0             # the visit pattern is left in
    assert s_two < 1.5             # three siblings: sqrt(1 + 1/3) and change


def test_two_scale_does_not_follow_large_scales():
    """A smooth structure shared by the siblings (an extended source they all
    see) is not in the visit term."""
    n, shape = 4, (128, 128)
    yy, xx = np.mgrid[:shape[0], :shape[1]]
    blob = 5.0 * np.exp(-((yy - 64) ** 2 + (xx - 64) ** 2) / (2 * 30.0 ** 2))
    resid = np.repeat(blob[None], n, axis=0).astype(np.float32)
    term = superbg.two_scale_term(resid, np.ones(resid.shape, bool),
                                  [1, 2, 3], size=15)
    assert np.abs(term).max() < 0.1 * blob.max()


def test_warm_pixels_found_at_either_sign():
    rng = np.random.default_rng(5)
    t = rng.normal(0, 1, (64, 64))
    t[10, 10] += 20.0
    t[30, 40] -= 20.0
    region = np.ones(t.shape, bool)
    region[30, 40] = False
    warm = superbg.warm_pixels(t, region, nsigma=6.0)
    assert warm[10, 10] and not warm[30, 40]
    assert warm.sum() == 1


def test_regions_full_array_and_subarray():
    full = constants.regions(constants.FULL_SHAPE, 'FULL')
    assert full == [constants.IMAGER, constants.LYOT]
    m = constants.region_mask(constants.FULL_SHAPE)
    assert m[500, 700] and m[900, 100] and not m[300, 100] and not m[500, 2]
    assert constants.regions((512, 512), 'BRIGHTSKY') == [
        (slice(0, 512), slice(0, 512))]


def test_row_and_column_terms_recover_offsets_and_carry_no_level():
    rng = np.random.default_rng(6)
    shape = (120, 160)
    rows = rng.normal(0, 2, shape[0])
    cols = rng.normal(0, 2, shape[1])
    data = rng.normal(0, 0.2, shape) + rows[:, None] + cols[None, :] + 7.0
    mask = np.zeros(shape, bool)
    data[40:50, 60:80] += 100.0
    mask[40:50, 60:80] = True
    vcol, h = readout.striping(data, mask)
    clean = data - vcol - h
    assert abs(np.median(clean[~mask]) - 7.0) < 0.5      # level untouched
    assert np.std(clean[~mask]) < 0.25
    assert abs(np.median(h)) < 1e-9


def test_row_term_measured_on_given_columns_applies_full_width():
    rng = np.random.default_rng(7)
    shape = (80, 120)
    rows = rng.normal(0, 2, shape[0])
    data = rng.normal(0, 0.1, shape) + rows[:, None]
    data[:, :40] += 50.0                    # another region, other level
    mask = np.zeros(shape, bool)
    h = readout.row_term(data, mask, cols=slice(40, 120))
    assert np.allclose(h[:, 0], h[:, 100])
    assert np.std((data - h)[:, 40:]) < 0.15
