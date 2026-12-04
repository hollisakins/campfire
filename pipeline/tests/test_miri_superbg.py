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


def _pool_case():
    # visits of 4 exposures at days 0, 1, 4, 9 and 40
    days = [0.0, 1.0, 4.0, 9.0, 40.0]
    mjd = np.repeat(days, 4) + np.tile([0.0, 0.01, 0.02, 0.03], len(days))
    visit = np.repeat(np.arange(len(days)), 4)
    return mjd, visit


def test_visit_pools_take_the_nearest_in_time_within_the_limit():
    mjd, visit = _pool_case()
    lev = np.full(len(mjd), 100.0)
    pools, short = superbg.visit_pools(mjd, visit, lev, max_days=5.1,
                                       level_tolerance=0.1, max_pool=48,
                                       min_pool=8)
    # day 0 reaches days 1 and 4, not day 9; day 9 reaches day 4 only
    assert set(visit[pools[0]]) == {0, 1, 2}
    assert set(visit[pools[3]]) == {2, 3}
    assert not short[0] and not short[3]
    # the pool is capped at the nearest, own exposures first
    pools, _ = superbg.visit_pools(mjd, visit, lev, max_days=5.0,
                                   level_tolerance=0.1, max_pool=8, min_pool=8)
    assert set(visit[pools[0]]) == {0, 1} and len(pools[0]) == 8


def test_visit_pools_short_pool_takes_the_nearest_anyway():
    mjd, visit = _pool_case()
    lev = np.full(len(mjd), 100.0)
    pools, short = superbg.visit_pools(mjd, visit, lev, max_days=5.1,
                                       level_tolerance=0.1, max_pool=48,
                                       min_pool=8)
    # day 40 has nothing within 5 days: its 4 plus the 4 nearest (day 9)
    assert short[4] and set(visit[pools[4]]) == {3, 4} and len(pools[4]) == 8
    assert not any(short[v] for v in range(4))


def test_visit_pools_level_limit_and_unknown_levels():
    mjd, visit = _pool_case()
    lev = np.full(len(mjd), 100.0)
    lev[visit == 1] = 125.0                       # day 1 is 25% brighter
    kw = dict(max_days=5.0, max_pool=48, min_pool=4)
    pools, _ = superbg.visit_pools(mjd, visit, lev, level_tolerance=0.1, **kw)
    assert set(visit[pools[0]]) == {0, 2}
    pools, _ = superbg.visit_pools(mjd, visit, lev, level_tolerance=None, **kw)
    assert set(visit[pools[0]]) == {0, 1, 2}
    lev[visit == 1] = np.nan                      # unknown: passes the limit
    pools, _ = superbg.visit_pools(mjd, visit, lev, level_tolerance=0.1, **kw)
    assert set(visit[pools[0]]) == {0, 1, 2}
    assert set(visit[pools[1]]) == {0, 1, 2}      # and applies none itself


def test_template_removes_fixed_pattern_to_the_noise():
    sci, pattern = _scene()
    usable = np.ones(sci.shape, bool)
    out = superbg.build_templates(sci, usable, mjd=np.arange(len(sci)) * 0.01,
                                  visit=np.arange(len(sci)) // 4)
    assert out['cover'].all() and not out['short'].any()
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


def test_visits_far_apart_in_time_do_not_share_a_template():
    rng = np.random.default_rng(3)
    n, shape = 28, (96, 112)
    p0 = 3.0 * rng.normal(0, 1, shape)
    p1 = 3.0 * rng.normal(0, 1, shape)
    sci = rng.normal(0, 1, (n,) + shape)
    sci[:14] += p0
    sci[14:] += p1
    mjd = np.r_[np.zeros(14), np.full(14, 30.0)]
    visit = np.r_[np.arange(14) // 4, 10 + np.arange(14) // 4]
    out = superbg.build_templates(sci.astype(np.float32),
                                  np.ones(sci.shape, bool), mjd=mjd,
                                  visit=visit, min_pool=12)
    assert all(p.max() < 14 for v, p in out['pools'].items() if v < 10)
    assert all(p.min() >= 14 for v, p in out['pools'].items() if v >= 10)
    assert not out['short'].any() and out['span_days'].max() == 0
    for i in (0, 20):
        assert np.std(sci[i] - out['template'][i]) < 1.12


def test_a_short_pool_gets_no_two_scale_term_and_no_level_limit_by_default():
    """A visit far from the rest takes the nearest ``min_pool`` and nothing
    more: the visit term stays a per-filter choice, and levels do not limit
    the pool unless a tolerance is set."""
    rng = np.random.default_rng(3)
    visit = np.repeat(np.arange(4), 4)
    mjd = np.repeat([0.0, 1.0, 2.0, 40.0], 4) + np.tile(np.arange(4) * 0.01, 4)
    sci = rng.normal(0, 1, (16, 24, 24)).astype('f4')
    levels = np.repeat([1.0, 1.5, 2.0, 5.0], 4)
    out = superbg.build_templates(sci, np.ones(sci.shape, bool), mjd, visit,
                                  min_pool=8, levels=levels)
    assert out['short'][visit == 3].all() and not out['short'][visit < 3].any()
    assert not out['two_scale'].any()
    assert (out['n_donors'][visit < 3] == 11).all()


def test_auxiliary_exposures_never_fill_a_short_pool():
    """Inside the limits an auxiliary exposure is a donor like any other;
    outside them the pool is filled from the field's own exposures only."""
    visit = np.repeat(np.arange(5), 4)
    #        own    own    aux    aux    own (isolated)
    mjd = np.repeat([0.0, 1.0, 2.0, 30.0, 40.0], 4)
    aux = np.repeat([False, False, True, True, False], 4)
    lev = np.full(20, np.nan)
    pools, short = superbg.visit_pools(mjd, visit, lev, max_days=5.0,
                                       min_pool=12, auxiliary=aux)
    # visits 0-1 take the auxiliary visit 2, which is within 5 d
    assert set(visit[pools[0]]) == {0, 1, 2} and not short[0]
    # visit 4 has only itself in 5 d: the nearest are auxiliary (10 d away),
    # but it is filled from its own field, 39-40 d away
    assert short[4] and set(visit[pools[4]]) == {0, 1, 4}
    assert len(pools[4]) == 12
    # without the flag the nearest would have been taken
    pools, _ = superbg.visit_pools(mjd, visit, lev, max_days=5.0, min_pool=12)
    assert set(visit[pools[4]]) == {2, 3, 4}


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
