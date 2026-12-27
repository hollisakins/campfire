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


def test_by_filter_replaces_keys_and_zero_max_days_is_no_limit():
    """``[miri.superbg.by_filter.<filter>]`` overrides the step's keys for
    that filter only; ``max_days = 0`` takes donors at any distance."""
    from campfire_pipeline.miri.steps import superbg as step
    cfg = {'max_days': 5.0, 'max_pool': 48,
           'by_filter': {'F770W': {'max_days': 0}}}
    assert step.filter_config(cfg, 'f1800w') == {'max_days': 5.0,
                                                  'max_pool': 48}
    wide = step.filter_config(cfg, 'f770w')
    assert wide == {'max_days': 0, 'max_pool': 48}
    assert step.max_days_of(wide) == np.inf
    assert step.max_days_of({'max_days': 5.0}) == 5.0

    visit = np.repeat(np.arange(4), 4)
    mjd = np.repeat([0.0, 1.0, 2.0, 400.0], 4)
    lev = np.full(16, np.nan)
    pools, short = superbg.visit_pools(mjd, visit, lev, max_days=np.inf,
                                       min_pool=12)
    assert len(pools[3]) == 16 and not short[3]
    pools, short = superbg.visit_pools(mjd, visit, lev, max_days=5.0,
                                       min_pool=12)
    assert len(pools[3]) == 12 and short[3]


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


def test_two_scale_needs_min_pool_donors():
    """A pool of one visit of four exposures (three donors each) gets no
    visit term; the same visit among enough donors does."""
    rng = np.random.default_rng(5)
    sci = rng.normal(0, 1, (16, 24, 24)).astype('f4')
    usable = np.ones(sci.shape, bool)
    visit = np.repeat(np.arange(4), 4)
    few = superbg.build_templates(sci[:4], usable[:4], np.zeros(4), visit[:4],
                                  two_scale=True, min_pool=12)
    assert (few['n_donors'] == 3).all() and not few['two_scale'].any()
    many = superbg.build_templates(sci, usable, np.zeros(16), visit,
                                   two_scale=True, min_pool=12)
    assert (many['n_donors'] == 15).all() and many['two_scale'].all()
    assert superbg.two_scale_allowed(np.arange(13), 0, 12)
    assert not superbg.two_scale_allowed(np.arange(12), 0, 12)


def test_donor_match_removes_the_disk_of_a_subset_of_donors():
    """Visit 0 (8 exposures, no dithers) masks the same disk; the other
    visits' frames carry a gradient visit 0 does not. Inside the disk visit
    0's template comes from the other visits alone and is offset; matching
    each donor to the pool's median at large scales removes the offset."""
    rng = np.random.default_rng(6)
    n, shape = 16, (128, 128)
    visit = np.r_[np.zeros(8, int), np.ones(4, int), np.full(4, 2)]
    yy, xx = np.mgrid[:shape[0], :shape[1]]
    fixed = 2.0 * rng.normal(0, 1, shape)
    sci = rng.normal(0, 0.3, (n,) + shape) + fixed[None]
    for i in range(8, n):                                   # other visits
        sci[i] += visit[i] * 1.0 * (xx - 64) / 64.0
    sci = sci.astype(np.float32)
    usable = np.ones(sci.shape, bool)
    disk = np.hypot(yy - 64, xx - 90) < 16
    usable[:8] &= ~disk
    kw = dict(mjd=np.zeros(n), visit=visit, max_pool=48, min_pool=4)
    plain = superbg.build_templates(sci, usable, **kw)
    matched = superbg.build_templates(sci, usable, donor_match=16, **kw)
    ring = (np.hypot(yy - 64, xx - 90) > 20) & (np.hypot(yy - 64, xx - 90) < 30)
    def step(out):
        r = sci[0] - out['template'][0]
        return abs(np.median(r[disk]) - np.median(r[ring]))
    assert step(plain) > 0.2
    assert step(matched) < 0.05
    assert np.std((sci[0] - matched['template'][0])[ring]) < 0.4


def _mixed_lengths():
    """Two visits, each with 3 short and 3 long ramps, whose smooth patterns
    differ by a band; a disk every short ramp masks."""
    rng = np.random.default_rng(7)
    n, shape = 12, (96, 96)
    visit = np.repeat([0, 1], 6)
    lengths = (['FASTR1 20'] * 3 + ['FASTR1 36'] * 3) * 2
    fixed = 2.0 * rng.normal(0, 1, shape)
    sci = rng.normal(0, 0.3, (n,) + shape) + fixed
    band = np.zeros(shape, bool)
    band[:, 40:60] = True
    for i in range(n):
        if lengths[i].endswith('20'):
            sci[i][band] -= 1.0
    yy, xx = np.mgrid[:shape[0], :shape[1]]
    disk = np.hypot(yy - 50, xx - 80) < 4
    usable = np.ones(sci.shape, bool)
    for i in range(n):
        if lengths[i].endswith('20'):
            usable[i] &= ~disk
    return (sci.astype(np.float32), usable, np.zeros(n), visit, lengths,
            band, disk)


def test_length_match_gives_each_ramp_length_its_own_pattern():
    sci, usable, mjd, visit, lengths, band, disk = _mixed_lengths()
    kw = dict(min_pool=4, donor_match=16)
    plain = superbg.build_templates(sci, usable, mjd, visit, **kw)
    out = superbg.build_templates(sci, usable, mjd, visit, lengths=lengths,
                                  length_match=2.0, **kw)
    assert out['length_matched'].all() and not plain['length_matched'].any()

    def step(o, i):
        r = sci[i] - o['template'][i]
        return np.median(r[band]) - np.median(r[~band])
    for i in (0, 3):
        assert abs(step(plain, i)) > 0.3
        assert abs(step(out, i)) < 0.1
        # no noisier than the whole pool's template, pixel by pixel
        away = ~band & ~disk
        away[:, 32:68] = False
        assert (np.std((sci[i] - out['template'][i])[away])
                < 1.03 * np.std((sci[i] - plain['template'][i])[away]))
    # masked in every same-length donor: still has the pool's template
    assert out['cover'][0][disk].all()
    assert abs(np.median((sci[0] - out['template'][0])[disk])
               - np.median((sci[0] - out['template'][0])[~band])) < 0.25


def test_length_match_leaves_one_length_and_too_few_donors_alone():
    sci, usable, mjd, visit, lengths, _, _ = _mixed_lengths()
    kw = dict(min_pool=4, donor_match=16)
    plain = superbg.build_templates(sci, usable, mjd, visit, **kw)
    few = ['FASTR1 36'] * 9 + ['FASTR1 20'] * 3      # 2 donors of its length
    for lab in (['FASTR1 20'] * 12, few):
        out = superbg.build_templates(sci, usable, mjd, visit, lengths=lab,
                                      length_match=2.0, **kw)
        assert not out['length_matched'][-1]
        np.testing.assert_array_equal(out['template'][-1],
                                      plain['template'][-1])


def test_fill_pool_takes_a_masked_disk_from_all_other_visits():
    """Visit 0 (8 exposures, no dithers) masks the same disk in every one;
    its pool's other visit (4 noisy frames with a pattern of their own) is
    the only donor there. Filling the disk from all other visits (24
    frames) removes that visit's pattern and most of its noise, and leaves
    the template outside the disk as it was."""
    rng = np.random.default_rng(11)
    shape = (96, 96)
    visit = np.r_[np.zeros(8, int), np.ones(4, int), np.repeat([2, 3, 4], 8)]
    n = len(visit)
    yy, xx = np.mgrid[:shape[0], :shape[1]]
    fixed = rng.normal(0, 1, shape)
    noise = np.where(visit == 1, 1.0, 0.2)[:, None, None]
    sci = fixed[None] + noise * rng.normal(0, 1, (n,) + shape)
    disk = np.hypot(yy - 48, xx - 48) < 14
    sci[visit == 1] += 0.5 * disk                    # visit 1's own pattern
    sci = sci.astype(np.float32)
    usable = np.ones(sci.shape, bool)
    usable[visit == 0] &= ~disk
    pools = {v: np.nonzero(np.isin(visit, [v, 1] if v == 0 else [v]))[0]
             for v in range(5)}
    kw = dict(mjd=np.zeros(n), visit=visit, pools=pools, donor_match=16)
    base = superbg.build_templates(sci, usable, **kw)
    fill = superbg.build_templates(sci, usable, fill_pool=16, **kw)
    r0 = (sci[0] - base['template'][0])[disk]
    r1 = (sci[0] - fill['template'][0])[disk]
    assert abs(np.median(r0)) > 0.3 and abs(np.median(r1)) < 0.05
    assert np.std(r1) < 0.6 * np.std(r0)
    assert np.array_equal(base['template'][0][~disk], fill['template'][0][~disk])
    assert np.array_equal(base['template'][visit != 0], fill['template'][visit != 0])


def test_fill_from_all_leaves_a_one_exposure_visit():
    """A visit of one exposure already takes its template from other
    visits; the fill leaves it alone."""
    rng = np.random.default_rng(12)
    z = rng.normal(0, 1, (5, 32, 32)).astype(np.float32)
    t = rng.normal(0, 1, (5, 32, 32)).astype(np.float32)
    cover = np.ones(z.shape, bool)
    out = superbg.fill_from_all(z, t, cover, np.array([0, 1, 1, 1, 1]), 8)
    assert np.array_equal(out[0], t[0])


def test_mesh_smooth_follows_a_gradient_and_ignores_edge_rows():
    """The mesh follows a smooth gradient, holes included, and a few rows
    of their own at the frame's edge do not spread into it."""
    rng = np.random.default_rng(7)
    yy, xx = np.mgrid[:256, :258]
    img = (rng.normal(0, 1, yy.shape) + 0.01 * xx).astype(np.float32)
    img[100:140, 100:140] = np.nan
    sm = superbg.mesh_smooth(img, 32)
    assert np.abs(sm - 0.01 * xx)[32:-32, 32:-32].max() < 0.25
    edge = rng.normal(0, 1, yy.shape).astype(np.float32)
    edge[-4:] += 5.0
    assert np.abs(superbg.mesh_smooth(edge, 32)).max() < 0.2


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


def test_windowed_rows_follow_each_region_and_a_drift_along_the_row():
    """On top of the full-width row term (measured on one region), windowed
    rows remove levels that differ between regions and drift along the row;
    without shrinking they take them out, with it they fade to 0 under a
    mask that covers a whole window."""
    rng = np.random.default_rng(8)
    shape = (120, 400)
    yy, xx = np.mgrid[:shape[0], :shape[1]]
    regions = [(slice(0, 120), slice(100, 400)), (slice(0, 120), slice(0, 100))]
    pattern = np.where(xx < 100, 2.0 * np.sin(yy / 3.0),
                       np.sin(yy / 4.0) * (xx - 100) / 300.0)
    data = rng.normal(0, 0.1, shape) + pattern
    mask = np.zeros(shape, bool)
    kw = dict(row_cols=regions[0][1], columns=False, regions=regions)
    full = readout.striping(data, mask, **kw)[1]
    win = readout.striping(data, mask, row_window=60, window_shrink=0, **kw)[1]
    assert np.std((pattern - full)[:, :100]) > 1.0
    assert np.std((pattern - win)[:, :100]) < 0.1
    assert np.std((pattern - win)[:, 100:]) < 0.1
    shr = readout.striping(data, mask, row_window=60, window_shrink=60, **kw)[1]
    assert np.std((pattern - shr)[:, :100]) < 0.6 * np.std((pattern - full)[:, :100])
    # a block covering whole windows: the windowed part fades to 0 inside it
    mask[40:70, 160:340] = True
    resid = data - full
    w = readout.windowed_term(resid, mask, regions, 60, 1, shrink=60)
    assert np.abs(w[50:60, 230:270]).max() < 1e-9
    assert np.abs(np.diff(w[50:60, 100:], axis=1)).max() < 0.05   # no jumps


def test_fill_holes_follows_large_scales_and_leaves_known_pixels():
    yy, xx = np.mgrid[:96, :112]
    smooth = (0.05 * xx + 0.02 * yy).astype(np.float32)
    known = np.ones(smooth.shape, bool)
    known[40:52, 50:62] = False             # a hole of 12 pixels
    known[10:70, 5:45] = False              # one too wide for the first scale
    damaged = np.where(known, smooth, 99.0)
    filled, defined = superbg.fill_holes(damaged, known, 4)
    assert defined.all()
    assert np.array_equal(filled[known], smooth[known])
    assert np.abs(filled - smooth)[40:52, 50:62].max() < 0.2
    assert np.abs(filled - smooth)[10:70, 5:45].max() < 1.0


def test_fill_holes_reports_what_it_cannot_reach():
    known = np.zeros((96, 112), bool)
    known[:, :4] = True
    filled, defined = superbg.fill_holes(np.ones(known.shape, np.float32),
                                         known, 2, levels=1)
    assert defined[:, :6].all() and not defined[:, 60:].any()
    assert np.all(filled[~defined] == 0)


def test_template_noise_counts_shallow_donors_for_what_they_are_worth():
    z = np.zeros((6, 4, 4), np.float32)
    z[1:, 0, 0] = np.nan                    # only exposure 0 behind this pixel
    sigma = np.array([4.0, 1.0, 1.0, 1.0, 1.0, 1.0])
    pools = [np.arange(6)] * 6
    noise = superbg.template_noise(z, pools, sigma)
    # five equal donors: 1.2533 sigma / sqrt(5); one shallow donor: its own
    assert np.isclose(noise[0, 1, 1], 1.2533 / np.sqrt(5), rtol=1e-3)
    assert np.isclose(noise[1, 0, 0], 1.2533 * 4.0, rtol=1e-3)
    assert np.isinf(noise[0, 0, 0])


def _small_dither_visit():
    """A deep visit whose sources never leave their pixels (masked in all of
    its exposures), in a field whose other exposures are four times noisier
    and far away in time."""
    rng = np.random.default_rng(5)
    n_deep, n_far, shape = 8, 8, (96, 112)
    yy, xx = np.mgrid[:shape[0], :shape[1]]
    pattern = (2.0 * np.sin(xx / 15.0) * np.cos(yy / 20.0)).astype(np.float32)
    noise = np.r_[np.full(n_deep, 1.0), np.full(n_far, 4.0)]
    sci = pattern[None] + rng.normal(0, 1, (n_deep + n_far,) + shape) \
        * noise[:, None, None]
    usable = np.ones(sci.shape, bool)
    usable[:n_deep, 30:50, 40:70] = False
    mjd = np.r_[np.zeros(n_deep), np.full(n_far, 300.0)]
    visit = np.r_[np.zeros(n_deep, int), np.ones(n_far, int)]
    return sci.astype(np.float32), usable, mjd, visit, pattern


def test_pixels_behind_noisy_donors_are_interpolated_not_subtracted():
    sci, usable, mjd, visit, pattern = _small_dither_visit()
    hole = np.zeros(sci.shape[1:], bool)
    hole[30:50, 40:70] = True
    off = superbg.build_templates(sci, usable, mjd, visit, min_pool=12)
    on = superbg.build_templates(sci, usable, mjd, visit, min_pool=12,
                                 hole_fill=4)
    # off: the hole is covered by four noisy donors and their noise goes in
    assert off['cover'][0][hole].all()
    assert (off['template'][0] - pattern)[hole].std() > 2.0
    # on: it is a hole, filled with the smooth pattern and none of the noise
    assert not on['cover'][0][hole].any() and on['filled'][0][hole].all()
    assert (on['template'][0] - pattern)[hole].std() < 0.5
    # outside it nothing changes
    assert np.array_equal(on['template'][0][~hole], off['template'][0][~hole])
    assert not on['filled'][0][~hole].any()


def test_hole_fill_leaves_a_well_covered_field_alone():
    sci, _ = _scene()
    usable = np.ones(sci.shape, bool)
    usable[:, 10, 10] = False               # masked in every exposure
    args = dict(mjd=np.zeros(len(sci)), visit=np.arange(len(sci)) // 4)
    off = superbg.build_templates(sci, usable, **args)
    on = superbg.build_templates(sci, usable, hole_fill=4, **args)
    assert np.array_equal(on['cover'], off['cover'])
    assert on['filled'].sum() == len(sci) and on['filled'][:, 10, 10].all()
    covered = off['cover']
    assert np.array_equal(on['template'][covered], off['template'][covered])


def test_hole_fill_stays_inside_the_region():
    sci, _ = _scene()
    usable = np.ones(sci.shape, bool)
    usable[:, :, 60:] = False
    region = np.zeros(sci.shape[1:], bool)
    region[:, :70] = True
    out = superbg.build_templates(sci, usable, mjd=np.zeros(len(sci)),
                                  visit=np.arange(len(sci)) // 4,
                                  hole_fill=4, region=region)
    assert out['filled'][0][:, 60:70].all()
    assert not out['filled'][0][:, 70:].any()
    assert np.all(out['template'][0][:, 70:] == 0)


def test_isolated_pixels_are_warm_pixels_and_never_sources():
    rng = np.random.default_rng(9)
    stack = rng.normal(0, 0.01, (96, 112)).astype(np.float32)
    yy, xx = np.mgrid[:96, :112]
    # a bright star as narrow as the F560W PSF (FWHM 1.9 pixels)
    stack += 50.0 * np.exp(-((yy - 30) ** 2 + (xx - 40) ** 2) / (2 * 0.81 ** 2))
    stack[60, 70] += 4.0                    # hot
    stack[20, 90] -= 4.0                    # dead
    stack[30, 42] += 4.0                    # hot, on the wing of the star
    region = np.ones(stack.shape, bool)
    found = superbg.isolated_pixels(stack, region, 5.0)
    assert found[60, 70] and found[20, 90]
    assert not found[28:33, 38:42].any()    # the star's core is not flagged
    assert found.sum() <= 4
    # warm_pixels alone takes the star for warm pixels
    assert superbg.warm_pixels(stack, region, 5.0)[30, 40]


def test_visit_mosaic_finds_a_source_no_exposure_shows():
    """Four dithered exposures of a source too faint for any one of them: the
    visit mosaic finds it, and its mask lands on the source in every
    exposure."""
    from campfire_pipeline.config import load_config
    from campfire_pipeline.miri import visitmask
    mask_cfg = load_config(None)['miri']['bkg']['mask']
    rng = np.random.default_rng(1)
    shape = (160, 170)
    dith = [(0.0, 0.0), (7.0, 3.0), (3.0, 9.0), (10.0, 11.0)]
    iy, ix = np.indices(shape, dtype=np.float64)
    resid, pixmaps = [], []
    src = (90.0, 80.0)                                   # mosaic (x, y)
    for dx, dy in dith:
        pm = np.stack([ix + dx, iy + dy], axis=-1)
        r2 = (pm[..., 0] - src[0]) ** 2 + (pm[..., 1] - src[1]) ** 2
        resid.append(rng.normal(0, 1, shape) + 1.1 * np.exp(-r2 / (2 * 2.0 ** 2)))
        pixmaps.append(pm)
    resid = np.array(resid, np.float32)
    usable = np.ones(resid.shape, bool)
    err = np.ones(resid.shape, np.float32)
    single = [visitmask.visit_mask((resid[k:k + 1], usable[k:k + 1], err[k:k + 1],
                                    np.array(pixmaps[k:k + 1]), (190, 200),
                                    'f770w', mask_cfg))[0] for k in range(4)]
    both = visitmask.visit_mask((resid, usable, err, np.array(pixmaps),
                                 (190, 200), 'f770w', mask_cfg))
    at = [(int(round(src[1] - dy)), int(round(src[0] - dx))) for dx, dy in dith]
    assert not any(single[k][at[k]] for k in range(4))
    assert all(both[k][at[k]] for k in range(4))


def test_user_mask_is_kept_in_every_pass():
    """Pixels of the mask file stay masked in the final masks, and only add
    to what the data's own detections mask."""
    from campfire_pipeline.config import load_config
    from campfire_pipeline.miri.steps.superbg import reduce_group
    rng = np.random.default_rng(5)
    n, shape = 8, (96, 112)
    sci = (rng.normal(0, 1, (n,) + shape)
           + rng.uniform(50, 60, n)[:, None, None]).astype(np.float32)
    err = np.ones(sci.shape, np.float32)
    good = np.ones(sci.shape, bool)
    cfg = dict(load_config(None)['miri']['superbg'], visit_masks=False, pool='time')
    mask_cfg = load_config(None)['miri']['bkg']['mask']
    user = np.zeros(sci.shape, bool)
    user[:, 40:50, 60:75] = True
    plain = reduce_group(sci, err, good, np.zeros(n), np.arange(n) // 4,
                         'f770w', cfg, mask_cfg)['srcmask']
    withm = reduce_group(sci, err, good, np.zeros(n), np.arange(n) // 4,
                         'f770w', cfg, mask_cfg, user_mask=user)['srcmask']
    assert withm[user].all()
    assert not plain[user].all()          # the file did mask something new


def test_select_pools_picks_visits_with_the_same_pattern():
    """Two families of visits with different detector patterns, interleaved
    in time: each visit's chosen pool comes from its own family, where the
    time pool mixes them."""
    rng = np.random.default_rng(7)
    shape = (80, 90)
    pat = [4.0 * rng.normal(0, 1, shape), 4.0 * rng.normal(0, 1, shape)]
    fam = np.array([0, 1, 0, 1, 0, 1, 0, 1])          # one per visit
    visit = np.repeat(np.arange(8), 4)
    mjd = visit * 0.5 + np.tile([0, 0.01, 0.02, 0.03], 8)
    z = (rng.normal(0, 1, (32,) + shape)
         + np.array([pat[fam[v]] for v in visit])).astype(np.float32)
    ref, _ = superbg.visit_pools(mjd, visit, np.full(32, np.nan))
    def check(pairs):
        return [float(np.mean([np.nanvar(z[i] - superbg.exposure_template(
            z, i, pool)[0]) for i in np.nonzero(visit == target)[0]]))
            for target, pool in pairs]

    pools, info = superbg.select_pools(z, visit, mjd, reference=ref,
                                       n_threads=2, check=check)
    for v in range(8):
        assert set(fam[visit[pools[v]]]) == {fam[v]}
        assert len(pools[v]) > 4                      # it did add visits
        assert info[v]['kept'] == 'search'
        assert info[v]['best'] < 0.98                 # beats time by the margin


def test_select_pools_switches_only_when_sure():
    """A check that gives aperture sums: a pool 10% better on 60 apertures
    is not resolved and the time pool stays; on 5000 it is, and switches."""
    rng = np.random.default_rng(7)
    shape = (80, 90)
    pat = [4.0 * rng.normal(0, 1, shape), 4.0 * rng.normal(0, 1, shape)]
    fam = np.array([0, 1, 0, 1, 0, 1, 0, 1])
    visit = np.repeat(np.arange(8), 4)
    mjd = visit * 0.5 + np.tile([0, 0.01, 0.02, 0.03], 8)
    z = (rng.normal(0, 1, (32,) + shape)
         + np.array([pat[fam[v]] for v in visit])).astype(np.float32)
    ref, _ = superbg.visit_pools(mjd, visit, np.full(32, np.nan))
    for n, kept in ((60, 'reference'), (5000, 'search')):
        def check(pairs):
            out = []
            for target, pool in pairs:
                is_ref = tuple(np.sort(pool)) == tuple(np.sort(ref[target]))
                out.append(rng.normal(0, 1.0 if is_ref else 0.9, n))
            return out
        pools, info = superbg.select_pools(z, visit, mjd, reference=ref,
                                           check=check)
        tested = [v for v in range(8) if info[v]['visits'] is not None
                  and info[v]['tried'] >= 2]
        assert tested
        for v in tested:
            assert info[v]['kept'] == kept, (n, info[v])


def test_aperture_grid_keeps_positions_one_exposure_masks():
    """A patch masked in one of four exposures (a bad region of that
    exposure) still holds apertures; a patch masked in all four (a source)
    holds none."""
    from campfire_pipeline.miri import visitmask
    shape = (120, 120)
    iy, ix = np.indices(shape, dtype=np.float64)
    pm = np.array([np.stack([ix, iy], -1)] * 4)
    use = np.ones((4,) + shape, bool)
    use[0, 10:50, 10:50] = False                     # one exposure only
    use[:, 70:110, 70:110] = False                   # every exposure
    ys, xs = visitmask.aperture_grid(use, pm, shape)
    one = (ys >= 13) & (ys < 47) & (xs >= 13) & (xs < 47)
    allm = (ys >= 67) & (ys < 113) & (xs >= 67) & (xs < 113)
    assert one.sum() > 10
    assert not (allm & (ys > 73) & (ys < 107) & (xs > 73) & (xs < 107)).any()


def test_visit_aperture_scatter_is_the_mosaic_aperture_noise():
    """Four dithered frames of unit white noise: the scatter of 0.33"
    apertures (29 pixels) in their mosaic is sqrt(29 / 4)."""
    from campfire_pipeline.miri import visitmask
    rng = np.random.default_rng(2)
    shape = (300, 310)
    r = rng.normal(0, 1, (4,) + shape).astype(np.float32)
    iy, ix = np.indices(shape, dtype=np.float64)
    pm = np.array([np.stack([ix + 3 * k, iy + 2 * k], -1) for k in range(4)])
    use = np.ones(r.shape, bool)
    grid = visitmask.aperture_grid(use, pm, (310, 325))
    assert visitmask._aperture().sum() == 29
    s = visitmask.aperture_scatter(r, use, pm, (310, 325), grid)
    assert abs(s / np.sqrt(29 / 4) - 1) < 0.07


def test_hole_in_every_frame_raises_the_aperture_scatter():
    """A residual left without a template in every frame of a visit (a hole
    flagged DO_NOT_USE in all of them) is a failed measurement, not a quiet
    patch: it raises the scatter instead of lowering it."""
    from campfire_pipeline.miri import visitmask
    rng = np.random.default_rng(3)
    shape = (300, 310)
    r = rng.normal(0, 1, (4,) + shape).astype(np.float32)
    iy, ix = np.indices(shape, dtype=np.float64)
    pm = np.array([np.stack([ix, iy], -1)] * 4)
    use = np.ones(r.shape, bool)
    grid = visitmask.aperture_grid(use, pm, shape)
    full = visitmask.aperture_scatter(r, use, pm, shape, grid)
    holed = use.copy()
    holed[:, :, :120] = False                         # 40% lost in every frame
    sums = visitmask.aperture_sums(r, holed, pm, shape, grid)
    assert np.isinf(sums).mean() > 0.3
    assert visitmask.scatter(sums) > full


def test_visit_grid_ignores_pixels_off_the_wcs_bounding_box(tmp_path):
    """A WCS that is NaN on part of the frame (reference columns off its
    bounding box) still gives the visit a finite grid."""
    from campfire_pipeline.miri import visitmask
    from _align_gwcs import build_canonical
    paths = []
    for k, dx in enumerate((0.0, 3e-5)):
        p = str(tmp_path / f'e{k}.fits')
        # 1060 columns: those beyond the helper's 1024-wide bounding box are NaN
        build_canonical(p, np.zeros((40, 1060), np.float32), ra_ref=80.0 + dx)
        paths.append(p)
    g = visitmask.geometry(paths, ['v', 'v'])
    ny, nx = g['shape']['v']
    assert 0 < ny < 10000 and 0 < nx < 10000
    pm = g['pixmap']
    assert np.isfinite(pm[:, :, :1024]).all()
    assert np.isnan(pm[:, :, 1030:]).all()
