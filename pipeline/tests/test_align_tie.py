"""Tests for the field-level visit tie (``imaging/align/tie.py``).

A synthetic field: static sources and moving stars on a patch of sky, seen by
overlapping "visits" at different epochs, each visit displaced by a known
linear map. The tie has to recover the maps from the sources the visits share,
place the field on the catalog, and use the stars at each visit's epoch.
"""

from __future__ import annotations

import numpy as np
import pytest
from astropy.table import Table
from astropy.time import Time

from campfire_pipeline.imaging.align import tie

RA0, DEC0 = 3.55, -30.37
ARCMIN = 6.0e4          # mas


def _sky(x_mas, y_mas):
    return tie._deproject(np.asarray(x_mas, float), np.asarray(y_mas, float), RA0, DEC0)


def _field(seed=0, n_src=1500, n_star=40, n_visit=6, noise=2.0, pm_error=0.0,
           filters=('f444w',), chromatic=0.0, visit_shift=20.0):
    """Exposure dicts (as ``tie.read_exposure`` returns them), the catalog, and
    the truth. Visits are 4x4 arcmin tiles in a row, half overlapping, two
    exposures each; visit i was taken 0.5 * i yr after 2022.5."""
    rng = np.random.default_rng(seed)
    width = (n_visit + 1) * 2.0 * ARCMIN
    sx = rng.uniform(-0.5 * width, 0.5 * width, n_src)
    sy = rng.uniform(-2 * ARCMIN, 2 * ARCMIN, n_src)
    gx0 = rng.uniform(-0.5 * width, 0.5 * width, n_star)
    gy0 = rng.uniform(-2 * ARCMIN, 2 * ARCMIN, n_star)
    pm = rng.normal(0, 8.0, (n_star, 2))                     # mas/yr, true
    pm_cat = pm + rng.normal(0, pm_error, (n_star, 2)) if pm_error else pm.copy()
    colour = rng.normal(0, chromatic, (len(filters), n_src, 2)) if chromatic else None

    exposures, truth = [], {}
    for v in range(n_visit):
        cx = (v - 0.5 * (n_visit - 1)) * 2.0 * ARCMIN
        year = 2022.5 + 0.5 * v
        mjd = Time(year, format='jyear').mjd
        for fi, filt in enumerate(filters):
            shift = rng.normal(0, visit_shift, 2)
            lin = rng.normal(0, 1.0, (2, 2))                  # mas / arcmin
            truth[f'jw{v:011d}:{filt}'] = (shift, lin, cx)
            ins = np.abs(sx - cx) < 2 * ARCMIN
            gx = gx0 + pm[:, 0] * (year - 2016.0)
            gy = gy0 + pm[:, 1] * (year - 2016.0)
            ing = np.abs(gx - cx) < 2 * ARCMIN
            px = np.r_[sx[ins] + (colour[fi, ins, 0] if chromatic else 0.0), gx[ing]]
            py = np.r_[sy[ins] + (colour[fi, ins, 1] if chromatic else 0.0), gy[ing]]
            # what the visit measures: truth displaced by MINUS its map
            xp, yp = (px - cx) / ARCMIN, py / ARCMIN
            mx = px - (shift[0] + lin[0, 0] * xp + lin[0, 1] * yp)
            my = py - (shift[1] + lin[1, 0] * xp + lin[1, 1] * yp)
            for e in range(2):
                ra, dec = _sky(mx + rng.normal(0, noise, len(mx)),
                               my + rng.normal(0, noise, len(my)))
                exposures.append(dict(
                    name=f'jw{v:011d}_02101_{e + 1:05d}_nrcalong', visit=f'jw{v:011d}',
                    exposure=f'jw{v:011d}_02101_{e + 1:05d}', module='a', filt=filt,
                    mjd=mjd, ra=ra, dec=dec, mag=np.full(len(ra), 22.0),
                    snr=np.full(len(ra), 100.0)))
    # catalog: half of the static sources with 50 mas errors; all stars at 2016
    cat = rng.random(n_src) < 0.5
    cra, cdec = _sky(sx[cat] + rng.normal(0, 50.0, cat.sum()),
                     sy[cat] + rng.normal(0, 50.0, cat.sum()))
    gra, gdec = _sky(gx0, gy0)
    nan = np.full(cat.sum(), np.nan)
    refcat = Table(dict(
        RA=np.r_[cra, gra], DEC=np.r_[cdec, gdec],
        mag=np.full(cat.sum() + n_star, 20.0), mag_err=np.full(cat.sum() + n_star, 0.1),
        ref_epoch=np.r_[nan, np.full(n_star, 2016.0)],
        pmra=np.r_[nan, pm_cat[:, 0]], pmdec=np.r_[nan, pm_cat[:, 1]],
        pmra_err=np.r_[nan, np.full(n_star, max(pm_error, 0.05))],
        pmdec_err=np.r_[nan, np.full(n_star, max(pm_error, 0.05))]))
    return exposures, refcat, truth, (sx, sy)


def _map_errors(result, truth):
    """Solved minus true shift per unit, mas."""
    out = []
    for row in result.units:
        shift, lin, cx = truth[row['unit']]
        out.append((row['dx_mas'] - shift[0], row['dy_mas'] - shift[1]))
    return np.array(out)


SPREAD = 0.5   # mas


def _spread(err):
    """How far the units are from each other, mas rms: the error of each
    unit's shift with the error common to all of them (where the catalog put
    the field) taken out."""
    return float(np.sqrt(np.mean((err - err.mean(0)) ** 2)))


def test_projection_round_trip():
    x = np.array([0.0, 3.0e5, -7.0e5, 1.0])
    y = np.array([0.0, -2.0e5, 4.0e5, -1.0])
    ra, dec = tie._deproject(x, y, RA0, DEC0)
    x2, y2 = tie._project(ra, dec, RA0, DEC0)
    assert np.allclose(x2, x, atol=1e-4) and np.allclose(y2, y, atol=1e-4)


def test_link_one_point_per_source_per_group():
    # two groups, three sources; group 1 has two points near source 0
    x = np.array([0.0, 1000.0, 2000.0, 5.0, 30.0, 1003.0])
    y = np.zeros(6)
    group = np.array([0, 0, 0, 1, 1, 1])
    src, n = tie._link(x, y, group, 50.0)
    assert src[3] == src[0] and src[5] == src[1]
    assert src[4] not in (src[0], src[1], src[2])       # the farther one is new
    assert n == 4


def test_recovers_visit_maps_and_ties_visits():
    exposures, refcat, truth, _ = _field()
    r = tie.tie_field(exposures, refcat, field_name='t')
    err = _map_errors(r, truth)
    # visits were 20 mas apart (per axis); tied to well under the noise of a source
    assert _spread(err) < SPREAD
    # every visit within a few mas of truth: set by the catalog (50 mas / sqrt(N))
    assert np.abs(err).max() < 5.0
    # relative placement is far better than absolute
    assert np.std(err, axis=0).max() < 1.5
    assert not r.units['weak'].any()
    assert len(r.consensus) > 1000
    assert {'RA', 'DEC', 'mag', 'mag_err'} <= set(r.consensus.colnames)


def test_stars_are_used_at_each_visit_epoch():
    """With no stationary catalog, the stars alone place the field. They move
    8 mas/yr and the visits span 2.5 yr, so stars taken at the catalog epoch
    (or at one common epoch) would be tens of mas off, differently per visit."""
    exposures, refcat, truth, _ = _field(seed=1)
    stars_only = refcat[np.isfinite(np.asarray(refcat['pmra'], float))]
    r = tie.tie_field(exposures, stars_only, field_name='t')
    err = _map_errors(r, truth)
    assert r.stats['n_star_detections'] > 50
    assert np.abs(err).max() < 3.0
    assert abs(r.stats['star_median_mas'][0]) < 1.0
    assert abs(r.stats['star_median_mas'][1]) < 1.0

    # control: the same stars with their motions removed are wrong by ~50-70 mas
    # per visit, so they are either rejected or drag the field; either way the
    # result above is not reproduced by a catalog without motions.
    frozen = stars_only.copy()
    frozen['pmra'] = 0.0
    frozen['pmdec'] = 0.0
    r0 = tie.tie_field(exposures, frozen, field_name='t')
    assert np.abs(_map_errors(r0, truth)).max() > 10.0


def test_star_proper_motion_error_is_one_unknown_per_star():
    """Catalog proper motions off by 1 mas/yr: over 7-9 yr each star is 7-9 mas
    from where the catalog puts it, the same way in every visit. Solving for
    that error per star keeps the stars consistent with the JWST ties."""
    exposures, refcat, truth, _ = _field(seed=2, pm_error=1.0)
    r = tie.tie_field(exposures, refcat, field_name='t')
    assert r.stats['tie_residual_mas'] < 1.5           # shared sources agree at their noise
    assert r.stats['star_residual_mas'] < 4.0      # not the 8 mas the errors imply
    assert np.abs(_map_errors(r, truth)).max() < 6.0


def test_weak_unit_is_reported_and_still_placed_by_the_catalog():
    exposures, refcat, truth, _ = _field(seed=3, n_visit=3)
    # a fourth visit far from the others: shares nothing
    far, far_cat, far_truth, _ = _field(seed=4, n_visit=1, n_src=400)
    for e in far:
        ra, dec = e['ra'], e['dec']
        x, y = tie._project(ra, dec, RA0, DEC0)
        e['ra'], e['dec'] = _sky(x + 30 * ARCMIN, y)
        e['visit'] = 'jw99999999999'
        e['exposure'] = e['exposure'].replace('jw00000000000', 'jw99999999999')
    x, y = tie._project(np.asarray(far_cat['RA']), np.asarray(far_cat['DEC']), RA0, DEC0)
    far_cat['RA'], far_cat['DEC'] = _sky(x + 30 * ARCMIN, y)
    stationary = ~np.isfinite(np.asarray(far_cat['pmra'], float))
    from astropy.table import vstack
    r = tie.tie_field(exposures + far, vstack([refcat, far_cat[stationary]]),
                      field_name='t')
    row = r.units[r.units['visit'] == 'jw99999999999'][0]
    assert row['weak'] and row['n_shared'] == 0
    shift = far_truth['jw00000000000:f444w'][0]
    # placed by ~200 catalog rows at 50 mas: within ~4 sigma of 3.5 mas
    assert abs(row['dx_mas'] - shift[0]) < 15.0 and abs(row['dy_mas'] - shift[1]) < 15.0
    assert (~r.units['weak']).sum() == 3


def test_two_filters_get_separate_maps_and_one_frame():
    exposures, refcat, truth, _ = _field(seed=5, filters=('f277w', 'f444w'),
                                         chromatic=3.0, n_visit=4)
    r = tie.tie_field(exposures, refcat, field_name='t')
    assert len(r.units) == 8 and set(r.units['filter']) == {'f277w', 'f444w'}
    err = _map_errors(r, truth)
    assert np.abs(err).max() < 6.0
    assert _spread(err) < SPREAD
    # the two filters of one visit were displaced independently (20 mas) and
    # end on the same frame
    for v in set(r.units['visit']):
        rows = r.units[r.units['visit'] == v]
        d = [np.array([row['dx_mas'], row['dy_mas']]) - truth[row['unit']][0] for row in rows]
        assert np.abs(d[0] - d[1]).max() < 1.5


def test_unaligned_or_empty_input_is_an_error():
    with pytest.raises(ValueError):
        tie.tie_field([None], Table(dict(RA=[1.0], DEC=[1.0], mag=[1.0], mag_err=[1.0])))


# --- what the align phase does with the tie ----------------------------------

def test_a_map_can_be_taken_out_again_and_compared():
    """The align phase ties from the pre-tie positions: it takes the map an
    exposure carries out of its detections, solves, and rewrites the exposure
    only if the new map differs from the one it carries."""
    from campfire_pipeline.imaging.align import tiemap

    exposures, refcat, truth, _ = _field(seed=11)
    first = tie.tie_field(exposures, refcat)
    assert first.units['max_shift_mas'].max() > 5.0
    maps = tiemap.unit_maps(first.units)
    tied = []
    for e in exposures:
        m = maps[tie.unit_key_of(e)]
        ra, dec = tiemap.apply_to_sky(e['ra'], e['dec'], m)
        # max_shift is the largest displacement of any of the unit's sources
        row = list(first.units['unit']).index(tie.unit_key_of(e))
        assert tiemap.shift_mas(e['ra'], e['dec'], m).max() <= \
            first.units['max_shift_mas'][row] + 1.0
        # the inverse takes the tied positions back to where they were
        bra, bdec = tiemap.invert_on_sky(ra, dec, m)
        assert np.max(np.hypot((bra - e['ra']) * np.cos(np.radians(DEC0)),
                               bdec - e['dec'])) * 3.6e6 < 1e-6
        tied.append(dict(e, ra=bra, dec=bdec, tie_map=m))
    # the same inputs give the same maps: nothing differs from what is carried
    second = tie.tie_field(tied, refcat)
    again = tiemap.unit_maps(second.units)
    for e in tied:
        diff = tiemap.difference_mas(e['ra'], e['dec'],
                                     again[tie.unit_key_of(e)], e['tie_map'])
        assert diff.max() < 1e-3
    # no map carried yet: the difference is the whole shift
    e = exposures[0]
    m = maps[tie.unit_key_of(e)]
    assert np.allclose(tiemap.difference_mas(e['ra'], e['dec'], m, None),
                       tiemap.shift_mas(e['ra'], e['dec'], m))
    # header round trip, and a map is only read while ALGNTIED is set
    cards = {k: v for k, (v, _) in tiemap.header_cards(m).items()}
    assert tiemap.map_from_header(dict(cards, ALGNTIED=True)) == m
    assert tiemap.map_from_header(dict(cards, ALGNTIED=False)) is None
    assert tiemap.map_from_header({'ALGNTIED': True}) is None


def test_catalog_rows_are_weighted_by_their_own_position_error():
    """A built reference catalog carries a position error per row. Rows marked
    precise place the field; rows marked poor do not drag it."""
    exposures, refcat, truth, _ = _field(seed=12, n_star=0)
    refcat = refcat['RA', 'DEC', 'mag', 'mag_err']
    rng = np.random.default_rng(0)
    good = rng.random(len(refcat)) < 0.5
    # the poor half is displaced by 40 mas in x; it says so (pos_err = 200)
    x, y = tie._project(np.asarray(refcat['RA']), np.asarray(refcat['DEC']), RA0, DEC0)
    ra, dec = _sky(np.where(good, x, x + 40.0), y)
    shifted = Table(dict(RA=ra, DEC=dec, mag=refcat['mag'], mag_err=refcat['mag_err']))
    shifted['pos_err'] = np.where(good, 5.0, 200.0).astype('float32')
    weighted = _map_errors(tie.tie_field(exposures, shifted), truth)
    # without the column every row has the configured error and the field
    # lands part of the way toward the displaced half
    plain = _map_errors(tie.tie_field(exposures, shifted['RA', 'DEC', 'mag', 'mag_err']),
                        truth)
    assert abs(weighted[:, 0].mean()) < 3.0
    assert abs(plain[:, 0].mean()) > 3.0 * abs(weighted[:, 0].mean())
    # a row with no usable error falls back to the configured value
    shifted['pos_err'] = np.float32(np.nan)
    fallback = _map_errors(tie.tie_field(exposures, shifted), truth)
    assert np.allclose(fallback, plain, atol=1e-6)


# --- detector shifts ---------------------------------------------------------

def _split_into_detectors(exposures, seed=3, offset=6.0, junk_visit=None):
    """Cut each exposure of the synthetic field into four "detectors" (the
    quadrants of its tile) and displace each (visit, detector) by its own
    offset. Returns the exposures and ``{(visit, detector): offset}``."""
    rng = np.random.default_rng(seed)
    out, truth = [], {}
    for e in exposures:
        x, y = tie._project(e['ra'], e['dec'], RA0, DEC0)
        cx = np.median(x)
        quad = (x > cx).astype(int) + 2 * (y > 0).astype(int)
        for q in range(4):
            det = f'nrca{q + 1}'
            key = (e['visit'], det)
            if key not in truth:
                truth[key] = rng.normal(0, offset, 2)
            m = quad == q
            ra, dec = _sky(x[m] - truth[key][0], y[m] - truth[key][1])
            out.append(dict(e, name=e['name'].replace('nrcalong', det), detector=det,
                            ra=ra, dec=dec, mag=e['mag'][m], snr=e['snr'][m]))
    return out, truth


def _detector_errors(result, exposures, sky):
    """How well detectors of different visits agree where they see the same
    sources: per pair of (visit, detector) with 30+ sources in common, the
    median difference of where the solved maps put them (mas).

    That is what the ties fix. In this field (identical tiles in a row, no
    dithers) the offset between the two halves of one visit is seen by no tie
    and is left to the prior and the catalog; real visits overlap at varying
    offsets and rolls."""
    from scipy.spatial import cKDTree
    from campfire_pipeline.imaging.align import tiemap
    maps = tiemap.unit_maps(result.units, result.detectors)
    tree = cKDTree(np.c_[sky[0], sky[1]])
    per = {}
    for e in exposures:
        ra, dec = tiemap.apply_to_sky(e['ra'], e['dec'], tiemap.map_of(maps, e))
        x, y = tie._project(ra, dec, RA0, DEC0)
        d, j = tree.query(np.c_[x, y])
        k = d < 60.0
        g = per.setdefault((e['visit'], e['detector']), {})
        for jj, ex, ey in zip(j[k], x[k] - sky[0][j[k]], y[k] - sky[1][j[k]]):
            g.setdefault(jj, []).append((ex, ey))
    keys = sorted(per)
    out = []
    for a in range(len(keys)):
        for b in range(a + 1, len(keys)):
            if keys[a][0] == keys[b][0]:
                continue
            common = set(per[keys[a]]) & set(per[keys[b]])
            if len(common) >= 30:
                out.append(np.median([np.mean(per[keys[a]][c], 0) - np.mean(per[keys[b]][c], 0)
                                      for c in common], axis=0))
    return np.array(out)


def test_which_detectors_take_a_shift():
    sw, lw = dict(detector='nrcb3'), dict(detector='nrcalong')
    assert tie.has_detector_shift(sw, 'sw') and not tie.has_detector_shift(lw, 'sw')
    assert tie.has_detector_shift(sw, 'all') and tie.has_detector_shift(lw, 'all')
    assert not tie.has_detector_shift(sw, 'none')
    assert not tie.has_detector_shift(dict(), 'all')          # no detector known
    with pytest.raises(ValueError):
        tie.has_detector_shift(sw, 'some')


def test_detector_shifts_are_recovered():
    # zero visit linear terms would not matter; the fixture's visit maps stay
    exposures, refcat, truth, sky = _field(visit_shift=5.0)
    split, dtruth = _split_into_detectors(exposures)
    with_shift = tie.tie_field(split, refcat, config=dict(detector_shift='sw'))
    without = tie.tie_field(split, refcat, config=dict(detector_shift='none'))
    assert without.detectors is None
    d = with_shift.detectors
    assert len(d) == 6 * 4
    # the outer detectors of the two end visits share no source with anything
    # and take no shift; the rest do
    assert 16 <= d['solved'].sum() < 24
    assert (d['n_shared'][~d['solved']] < 15).all()
    e_with = _detector_errors(with_shift, split, sky)
    e_without = _detector_errors(without, split, sky)
    assert len(e_with) >= 10
    # 6 mas offsets between detectors. Without the shifts the visit's linear
    # map soaks up what it can of them; with the shifts they are gone.
    rms_with = np.sqrt(np.mean(e_with ** 2))
    rms_without = np.sqrt(np.mean(e_without ** 2))
    assert rms_with < 0.6
    assert rms_without > 2.5 * rms_with
    assert with_shift.stats['tie_residual_mas'] < without.stats['tie_residual_mas']


def test_long_wavelength_detectors_take_a_shift_only_with_all():
    exposures, refcat, _, _ = _field()
    lw = [dict(e, detector='nrcalong') for e in exposures]
    assert tie.tie_field(lw, refcat, config=dict(detector_shift='sw')).detectors is None
    assert len(tie.tie_field(lw, refcat, config=dict(detector_shift='all')).detectors) == 6


def test_a_detector_with_few_ties_takes_no_shift():
    exposures, refcat, _, _ = _field(visit_shift=5.0)
    split, _ = _split_into_detectors(exposures, offset=0.0)
    # leave one detector of one visit with a handful of detections
    for e in split:
        if e['visit'] == 'jw00000000002' and e['detector'] == 'nrca1':
            for k in ('ra', 'dec', 'mag', 'snr'):
                e[k] = e[k][:6]
    r = tie.tie_field(split, refcat, config=dict(detector_shift='sw'))
    row = r.detectors[(r.detectors['unit'] == 'jw00000000002:f444w')
                      & (r.detectors['detector'] == 'nrca1')][0]
    assert not row['solved'] and row['dx_mas'] == 0.0 and row['dy_mas'] == 0.0
    full = tie.tie_field(_split_into_detectors(exposures, offset=0.0)[0], refcat,
                         config=dict(detector_shift='sw'))
    was = full.detectors[(full.detectors['unit'] == 'jw00000000002:f444w')
                         & (full.detectors['detector'] == 'nrca1')][0]
    assert was['solved']


def test_junk_does_not_capture_a_detector_shift():
    """A clump of false detections 90 mas off, on one detector of one visit,
    must not drag that detector (it did, 26 mas, before the staged solve)."""
    exposures, refcat, _, (sx, sy) = _field(visit_shift=5.0)
    split, dtruth = _split_into_detectors(exposures, offset=0.0)
    rng = np.random.default_rng(5)
    for e in split:
        if e['visit'] == 'jw00000000003' and e['detector'] == 'nrca2':
            x, y = tie._project(e['ra'], e['dec'], RA0, DEC0)
            n = len(x) // 3
            bad = rng.choice(len(x), n, replace=False)
            y[bad] -= 90.0
            e['ra'], e['dec'] = _sky(x, y)
    r = tie.tie_field(split, refcat, config=dict(detector_shift='sw'))
    row = r.detectors[(r.detectors['unit'] == 'jw00000000003:f444w')
                      & (r.detectors['detector'] == 'nrca2')][0]
    assert np.hypot(row['dx_mas'], row['dy_mas']) < 1.5


def test_a_visit_without_dithers_is_tied():
    """One exposure per detector: nothing can be seen twice, so the
    two-detection rule must not apply (it left such visits with no ties)."""
    exposures, refcat, truth, _ = _field()
    once = [dict(e, detector='nrcalong') for e in exposures
            if not (e['visit'] == 'jw00000000002' and e['name'].split('_')[2] == '00002')]
    r = tie.tie_field(once, refcat, config=dict(detector_shift='none'))
    row = r.units[r.units['visit'] == 'jw00000000002'][0]
    assert row['n_shared'] > 100 and not row['weak']
    assert _spread(_map_errors(r, truth)) < 2 * SPREAD


def test_read_exposure_counts_an_object_once(tmp_path):
    from astropy.io import fits
    ra = np.array([3.5, 3.5, 3.5 + 1e-9, 3.5005, 3.501])
    dec = np.array([-30.4, -30.4, -30.4, -30.4, -30.4])
    snr = np.array([100.0, 300.0, 200.0, 80.0, 90.0])
    cat = fits.BinTableHDU.from_columns([
        fits.Column(name='ra', format='D', array=ra),
        fits.Column(name='dec', format='D', array=dec),
        fits.Column(name='snr', format='D', array=snr),
        fits.Column(name='mag', format='D', array=np.arange(5.0))], name='ALGNCAT')
    hdr = fits.Header()
    hdr['CFP_ALGN'] = 'dof=coarse'
    hdr['FILTER'] = 'F210M'
    hdr['EXPMID'] = 60000.0
    path = tmp_path / 'jw01234001001_02101_00001_nrca1.fits'
    fits.HDUList([fits.PrimaryHDU(header=hdr), cat]).writeto(path)
    e = tie.read_exposure(str(path))
    assert e['detector'] == 'nrca1' and len(e['ra']) == 3
    # the brightest of the three coincident detections is the one kept
    assert sorted(e['snr']) == [80.0, 90.0, 300.0]
    assert sorted(e['mag']) == [1.0, 3.0, 4.0]


def test_eliminating_the_diagonal_block_gives_the_full_solution():
    """The Schur-complement path of the solve (sources and stars eliminated
    first) and the whole factorization agree, solutions and formal errors."""
    from scipy.sparse import random as sprandom
    from campfire_pipeline.imaging.align.tie import _solve_normal
    rng = np.random.default_rng(3)
    nk, ne = 12, 300                       # kept (units, detectors), eliminated
    # rows like ties: one eliminated unknown and a few kept ones each
    rows = []
    for j in range(ne):
        for _ in range(3):
            r = np.zeros(nk + ne)
            r[rng.choice(nk, 3, replace=False)] = rng.normal(size=3)
            r[nk + j] = -1.0
            rows.append(r)
    A = np.array(rows + [np.r_[np.eye(nk)[i], np.zeros(ne)] for i in range(nk)])
    from scipy.sparse import csc_matrix
    N = csc_matrix(A.T @ A)
    rhs = A.T @ rng.normal(size=len(A))
    full, err_full = _solve_normal(N, rhs, None, 6, True)
    fast, err_fast = _solve_normal(N, rhs, np.arange(nk, nk + ne), 6, True)
    np.testing.assert_allclose(fast, full, rtol=1e-8, atol=1e-10)
    np.testing.assert_allclose(err_fast, err_full, rtol=1e-8)
    np.testing.assert_allclose(full, np.linalg.solve(A.T @ A, rhs), rtol=1e-8,
                               atol=1e-10)
