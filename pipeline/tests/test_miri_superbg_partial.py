"""superbg's partial re-run: bkg undone, pools recorded, only changed visits
rebuilt."""

import os
from types import SimpleNamespace

import numpy as np
import pytest
from astropy.io import fits

from campfire_pipeline.miri import superbg
from campfire_pipeline.miri.steps import bkg
from campfire_pipeline.miri.steps import superbg as S

SHAPE = (24, 24)


def _exposure(path, mjd, seed):
    from stdatamodels.jwst.datamodels import ImageModel
    rng = np.random.default_rng(seed)
    m = ImageModel(SHAPE)
    m.data = (10 + rng.normal(size=SHAPE)).astype(np.float32)
    m.data[3, 4] = np.nan
    m.err = np.full(SHAPE, 0.5, np.float32)
    m.dq = np.zeros(SHAPE, np.uint32)
    m.dq[5, 6] = 1
    m.var_rnoise = np.full(SHAPE, 0.1, np.float32)
    m.var_poisson = np.full(SHAPE, 0.15, np.float32)
    m.var_poisson[7, 7] = 0
    m.var_flat = np.full(SHAPE, 0.0, np.float32)
    m.meta.instrument.name = 'MIRI'
    m.meta.instrument.detector = 'MIRIMAGE'
    m.meta.instrument.filter = 'F770W'
    m.meta.subarray.name = 'FULL'
    m.meta.exposure.mid_time = mjd
    os.makedirs(os.path.dirname(path), exist_ok=True)
    m.save(path)
    with fits.open(path, mode='update') as h:
        for k in S._INPUT_KEYS:
            h[0].header[k] = 'v1'
    return path


def _arrays(path):
    with fits.open(path) as h:
        return {k: h[k].data.copy() for k in
                ('SCI', 'ERR', 'DQ', 'VAR_RNOISE', 'VAR_POISSON', 'VAR_FLAT')}


def _fake_bkg(monkeypatch):
    def reduce_frame(sci, err, dq, var, filt, subarray, cfg,
                     components_out=None):
        corr = np.full(sci.shape, 0.5, np.float32) + np.arange(sci.shape[1])
        corr[9, 9] = np.nan                     # a finite pixel lost
        return corr, np.zeros(sci.shape, bool), np.isfinite(sci), 2.5, 0.5
    monkeypatch.setattr(bkg, 'reduce_frame', reduce_frame)


def test_bkg_keeps_what_it_did_and_undo_gives_the_frame_back(tmp_path,
                                                             monkeypatch):
    _fake_bkg(monkeypatch)
    path = _exposure(str(tmp_path / 'jw01207001001_02101_00001_mirimage.fits'),
                     60000.0, 0)
    before = _arrays(path)
    bkg.bkg_step(path, None, {})
    with fits.open(path) as h:
        assert h[0].header['BKGVARF'] == 2.5
        assert bkg.reversible(h[0].header, [x.name for x in h])
        sci, err, dq, var = bkg.undo(h)
        total = bkg.variance_before(h)
        # the lost pixel is flagged by the step, and only that one is its own
        assert h['DQ'].data[9, 9] & 1 and h['BKGDQ'].data.sum() == 2
    np.testing.assert_allclose(sci, before['SCI'], rtol=1e-6)
    assert np.isnan(sci[3, 4]) and sci[9, 9] == before['SCI'][9, 9]
    np.testing.assert_array_equal(dq, before['DQ'])
    np.testing.assert_allclose(err, before['ERR'], rtol=1e-6)
    for k in var:
        np.testing.assert_allclose(var[k], before[k], rtol=1e-5, atol=1e-7)
    np.testing.assert_allclose(total, before['VAR_RNOISE']
                               + before['VAR_POISSON'] + before['VAR_FLAT'],
                               rtol=1e-6)


def test_an_old_bkg_product_is_not_reversible():
    assert not bkg.reversible(fits.Header({'CFP_BKG': 'x'}), ['SCI'])
    assert bkg.reversible(fits.Header(), ['SCI'])


# --- the plan ---------------------------------------------------------------

def _record(names, visit, pools, sig='a', mf=''):
    return {'version': 1, 'config': 'h', 'mask_file': None,
            'exposures': {n: {'sig': sig, 'mf': mf} for n in names},
            'visits': {v: {'pool': p, 'time_pool': p} for v, p in pools.items()}}


NAMES = ['a1', 'a2', 'b1', 'b2', 'c1', 'c2']
VISIT = ['A', 'A', 'B', 'B', 'C', 'C']
POOLS = {'A': ['a1', 'a2', 'b1', 'b2'], 'B': ['a1', 'a2', 'b1', 'b2'],
         'C': ['c1', 'c2']}


def _plan(record, sig=None, mf=None, stored=None, names=NAMES, visit=VISIT,
          pools=POOLS, config='h'):
    n = len(names)
    return S.plan(names, visit, sig or ['a'] * n, mf or [''] * n,
                  stored or [True] * n, pools, record, config)


def test_plan_rebuilds_nothing_when_nothing_changed():
    assert _plan(_record(NAMES, VISIT, POOLS)) == set()


def test_plan_rebuilds_the_visits_whose_pool_holds_a_changed_exposure():
    rec = _record(NAMES, VISIT, POOLS)
    assert _plan(rec, sig=['a', 'a', 'b', 'a', 'a', 'a']) == {'A', 'B'}
    assert _plan(rec, mf=['', '', '', '', 'x', '']) == {'C'}
    # unstored: never written with a mask (e.g. remade from its uncal)
    assert _plan(rec, stored=[True] * 4 + [False, True]) == {'C'}


def test_plan_rebuilds_a_pool_that_lost_or_gained_an_exposure():
    rec = _record(NAMES, VISIT, POOLS)
    # c2 skipped: C's pool lost it
    assert _plan(rec, names=NAMES[:5], visit=VISIT[:5],
                 pools=dict(POOLS, C=['c1'])) == {'C'}
    # a new exposure joins C's time pool: C rebuilt, and the new one is in it
    assert _plan(rec, names=NAMES + ['c3'], visit=VISIT + ['C'],
                 pools=dict(POOLS, C=['c1', 'c2', 'c3'])) == {'C'}
    # a new visit near A and B enters their time pools
    new = dict(POOLS, A=POOLS['A'] + ['d1'], B=POOLS['B'] + ['d1'], D=['d1'])
    assert _plan(rec, names=NAMES + ['d1'], visit=VISIT + ['D'],
                 pools=new) == {'A', 'B', 'D'}


def test_plan_rebuilds_a_visit_filled_from_all_others_with_any_rebuild():
    rec = _record(NAMES, VISIT, POOLS)
    rec['visits']['C']['fill'] = True
    assert _plan(rec) == set()
    assert _plan(rec, sig=['b'] + ['a'] * 5) == {'A', 'B', 'C'}


def test_build_templates_says_which_took_the_fill():
    rng = np.random.default_rng(3)
    sci = (rng.normal(size=(8, 40, 40)) + 5).astype(np.float32)
    usable = np.ones(sci.shape, bool)
    usable[:4, 10:15, 10:15] = False        # every exposure of A masks it
    visit = np.repeat(['A', 'B'], 4)
    out = superbg.build_templates(sci, usable, np.zeros(8), visit,
                                  max_days=1, min_pool=4, fill_pool=8)
    np.testing.assert_array_equal(out['fill_used'], visit == 'A')


def test_plan_rebuilds_all_without_a_record_or_a_donor_mask():
    rec = _record(NAMES, VISIT, POOLS)
    assert _plan(None) is None
    assert _plan(rec, config='other') is None
    # c1 changed and is in C; a1 has no stored mask but is not rebuilt
    assert _plan(rec, sig=['a'] * 4 + ['b', 'a'],
                 stored=[False] + [True] * 5) == {'A', 'B', 'C'}


# --- templates of some exposures ---------------------------------------------

def test_templates_of_targets_are_those_of_the_full_build():
    rng = np.random.default_rng(1)
    n = 12
    sci = (rng.normal(size=(n, 40, 40)) + 5).astype(np.float32)
    usable = rng.random(sci.shape) > 0.2
    visit = np.repeat(['A', 'B', 'C'], 4)
    mjd = np.repeat([0.0, 0.3, 0.6], 4)
    kw = dict(max_days=1, min_pool=4, donor_match=8, fill_pool=8,
              two_scale=True, highpass_size=9)
    full = superbg.build_templates(sci, usable, mjd, visit, **kw)
    want = visit == 'B'
    part = superbg.build_templates(sci, usable, mjd, visit, targets=want, **kw)
    np.testing.assert_array_equal(part['template'][want],
                                  full['template'][want])
    np.testing.assert_array_equal(part['cover'][want], full['cover'][want])
    assert not part['template'][~want].any() and not part['cover'][~want].any()


def test_select_pools_searches_the_targets_only():
    rng = np.random.default_rng(2)
    z = rng.normal(size=(9, 30, 30)).astype(np.float32)
    visit = np.repeat(['A', 'B', 'C'], 3)
    ref = {v: np.arange(9) for v in 'ABC'}
    pools, info = superbg.select_pools(z, visit, np.repeat([0., 1, 2], 3),
                                       reference=ref, targets={'B'})
    assert set(info) == {'B'}
    np.testing.assert_array_equal(pools['A'], ref['A'])


# --- run_superbg end to end ---------------------------------------------------

CFG = {'min_exposures': 4, 'pool': 'time', 'visit_masks': False,
       'max_days': 1, 'min_pool': 2, 'max_pool': 48}


def _fake_group(calls):
    def reduce_group(sci, err, good, mjd, visit, filt, cfg, mask_cfg,
                     n_processes=1, levels=None, auxiliary=None, region=None,
                     geometry=None, user_mask=None, dq=None, paths=None,
                     bkg_config=None, subarray='FULL', targets=None,
                     fixed_mask=None, lengths=None):
        n = len(sci)
        want = np.ones(n, bool) if targets is None else targets
        pools = S._time_pools(mjd, visit, levels, cfg, auxiliary)
        srcmask = np.zeros(sci.shape, bool)
        if fixed_mask is not None:
            srcmask[~want] = fixed_mask[~want]
        for i in np.nonzero(want)[0]:
            srcmask[i, len(calls), i] = True      # a mask that marks the run
        calls.append(dict(sci=sci.copy(), targets=targets,
                          fixed=None if fixed_mask is None
                          else fixed_mask.copy()))
        z = np.zeros(sci.shape, bool)
        return dict(
            template=np.where(want[:, None, None], 1.0, 0.0).astype(np.float32)
            * np.ones(sci.shape, np.float32),
            cover=want[:, None, None] & np.ones(sci.shape, bool), filled=z,
            warm=z, srcmask=srcmask, pools=pools, short=np.zeros(n, bool),
            n_donors=np.full(n, 3), span_days=np.zeros(n),
            two_scale=np.zeros(n, bool), pool_mode='time',
            fill_used=np.zeros(n, bool), length_matched=np.zeros(n, bool),
            stacks={v: [np.zeros(SHAPE), np.zeros(SHAPE, bool), pools[v],
                        np.zeros(SHAPE, np.uint16)]
                    for v in pools if want[np.asarray(visit) == v].any()})
    return reduce_group


@pytest.fixture
def filt(tmp_path, monkeypatch):
    """Three visits of four exposures, far apart in time, so each visit's
    pool is its own; superbg's work stubbed (``reduce_group``) and bkg's."""
    _fake_bkg(monkeypatch)
    calls = []
    monkeypatch.setattr(S, 'reduce_group', _fake_group(calls))
    field = SimpleNamespace(superbg_dir=str(tmp_path / 'superbg'),
                            mask_dir=str(tmp_path / 'masks'))
    os.makedirs(field.superbg_dir)
    paths = [_exposure(str(tmp_path / 'f770w' /
                           f'jw0120700{v}001_02101_0000{k}_mirimage.fits'),
                       60000.0 + 10 * v + 0.01 * k, 10 * v + k)
             for v in (1, 2, 3) for k in (1, 2, 3, 4)]
    return SimpleNamespace(field=field, paths=paths, calls=calls,
                           original={p: _arrays(p) for p in paths})


def _run(f):
    return S.run_superbg(f.paths, f.field, 'f770w', CFG, {}, partial=True)


def test_a_changed_mask_rebuilds_its_visit_from_the_frames_first_seen(filt):
    f = filt
    assert _run(f) == f.paths                    # first run: all of them
    assert f.calls[0]['targets'] is None
    assert os.path.exists(os.path.join(f.field.superbg_dir,
                                       'pools_f770w.json'))
    for p in f.paths:
        bkg.bkg_step(p, None, {})
    assert _run(f) == [] and len(f.calls) == 1   # nothing changed

    # a new user mask on an exposure of the second visit
    with fits.open(f.paths[5], mode='update') as h:
        h[0].header['CFP_MASK'] = 'v2'
    before = {p: os.stat(p).st_mtime_ns for p in f.paths}
    written = _run(f)
    assert written == f.paths[4:8]
    call = f.calls[1]
    np.testing.assert_array_equal(call['targets'],
                                  np.repeat([False, True, False], 4))
    # every frame, donors included, read back to the one first seen
    for i, p in enumerate(f.paths):
        np.testing.assert_allclose(call['sci'][i], f.original[p]['SCI'],
                                   rtol=1e-6)
    # the donors' masks are the ones the first run kept
    for i in (0, 11):
        assert call['fixed'][i][0, i]
    # the rebuilt exposures go back to before bkg, which runs again
    for p in written:
        hdr = fits.getheader(p)
        assert 'CFP_BKG' not in hdr and 'BKGVARF' not in hdr
        assert hdr['CFP_SBKG'].startswith('pool=')
        now = _arrays(p)
        np.testing.assert_allclose(now['ERR'], f.original[p]['ERR'], rtol=1e-6)
        np.testing.assert_allclose(now['VAR_RNOISE'],
                                   f.original[p]['VAR_RNOISE'], rtol=1e-5)
        np.testing.assert_allclose(now['SCI'], f.original[p]['SCI'] - 1,
                                   rtol=1e-6)
    for p in f.paths[:4] + f.paths[8:]:
        assert os.stat(p).st_mtime_ns == before[p]
        assert 'CFP_BKG' in fits.getheader(p)
    assert _run(f) == []                         # the record was updated


def test_reset_from_superbg_reads_back_the_frame_before_bkg(filt):
    from campfire_pipeline.common import cfp
    f = filt
    _run(f)
    p = f.paths[0]
    bkg.bkg_step(p, None, {})
    cfp.clear_from(p, 'CFP_SBKG', keyset=cfp.MIRI)
    assert 'CFP_BKG' not in fits.getheader(p)
    np.testing.assert_allclose(S._read(p)['sci'], f.original[p]['SCI'],
                               rtol=1e-6)


def test_a_group_left_too_small_is_put_back_before_superbg_and_bkg(filt):
    f = filt
    _run(f)
    for p in f.paths:
        bkg.bkg_step(p, None, {})
    small = f.paths[:3]
    fresh = small[:2]
    written = S.run_superbg(small, f.field, 'f770w', CFG, {}, partial=True)
    assert written == small
    for p in small:
        hdr = fits.getheader(p)
        assert hdr['CFP_SBKG'].startswith('skipped') and 'CFP_BKG' not in hdr
        np.testing.assert_allclose(_arrays(p)['SCI'], f.original[p]['SCI'],
                                   rtol=1e-6)
        np.testing.assert_allclose(_arrays(p)['ERR'], f.original[p]['ERR'],
                                   rtol=1e-6)
    # with no template to take back, a frame keeps the bkg run on it since
    bkg.bkg_step(fresh[0], None, {})
    S.run_superbg(fresh, f.field, 'f770w', CFG, {})
    assert 'CFP_BKG' in fits.getheader(fresh[0])


def test_a_filter_stamped_before_the_record_is_left_alone(filt):
    f = filt
    _run(f)
    os.remove(os.path.join(f.field.superbg_dir, 'pools_f770w.json'))
    assert _run(f) == [] and len(f.calls) == 1
