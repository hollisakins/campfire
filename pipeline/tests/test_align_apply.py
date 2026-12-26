"""Integration tests for the NIRCam align I/O layer (nircam/align/apply.py).

Builds real canonical ImageModel FITS (persistable gwcs + injected offset + DAO-
detectable sources + SRCMASK), runs align_exposure_group, and checks the on-disk
contract: CFP_ALGN stamp, the corrected gwcs persisted and now maps sources onto
the reference catalog, SRCMASK survives, NOT_ALIGNED preserves the WCS,
idempotency, and overwrite does not double-correct.
"""

import os

import numpy as np
import pytest
from astropy.coordinates import SkyCoord
from astropy.io import fits
from astropy.table import Table

from _align_gwcs import (
    HAVE_PERSISTABLE_WCS, build_canonical, inject_sources, make_persistable_wcs,
)
from campfire_pipeline.common import cfp
from campfire_pipeline.nircam.align.apply import align_exposure_group
from campfire_pipeline.nircam.association import ExposureMember

pytestmark = pytest.mark.skipif(
    not HAVE_PERSISTABLE_WCS, reason="jwst persistable-gwcs builder unavailable")

_TOKEN = 'jw01727028001_04101_00003'
_DETS = ['nrca1', 'nrca2', 'nrca3', 'nrca4', 'nrcb1']
_COSD = float(np.cos(np.deg2rad(-30.0)))
_SHAPE = (2048, 1024)



def _make_exposure(tmp_path, n_det=2, offset=(2.0, 0.0), per_det_extra=None,
                   seed=0, srcmask=True):
    """Return (members, refcat, xy_by_detector)."""
    rng = np.random.default_rng(seed)
    per_det_extra = per_det_extra or {}
    members, ref_ra, ref_dec, xy_by = [], [], [], {}
    for i, det in enumerate(_DETS[:n_det]):
        x = rng.uniform(50, 950, 40)
        y = rng.uniform(50, 2000, 40)
        xy_by[det] = (x, y)
        base_ra = 80.0 + i * 0.02 / _COSD
        truth = make_persistable_wcs(ra_ref=base_ra, dec_ref=-30.0)
        rt, dt = truth(x, y)
        ref_ra.append(np.asarray(rt, float))
        ref_dec.append(np.asarray(dt, float))

        dx, dy = offset
        ex, ey = per_det_extra.get(i, (0.0, 0.0))
        off_ra = base_ra + (dx + ex) / 3600.0 / _COSD
        off_dec = -30.0 + (dy + ey) / 3600.0
        sci = inject_sources(_SHAPE, (x, y), rng)
        sm = None
        if srcmask:
            sm = np.zeros(_SHAPE, 'uint8')
            sm[100:110, 100:110] = 1
        path = str(tmp_path / f'{_TOKEN}_{det}.fits')
        build_canonical(path, sci, ra_ref=off_ra, dec_ref=off_dec, srcmask=sm)
        members.append(ExposureMember(path=path, filter_name='f200w',
                                      rootname=f'{_TOKEN}_{det}', detector=det))
    refcat = Table({'RA': np.concatenate(ref_ra),
                    'DEC': np.concatenate(ref_dec)})
    refcat.meta['name'] = 't'
    return members, refcat, xy_by


def _cfp_algn(path):
    with fits.open(path) as h:
        return h[0].header.get('CFP_ALGN', '')


def _reload_residual(path, xy, refcat):
    from jwst.datamodels import ImageModel
    m = ImageModel(path)
    ra, dec = m.meta.wcs(xy[0], xy[1])
    m.close()
    ref = SkyCoord(refcat['RA'], refcat['DEC'], unit='deg')
    _, d2d, _ = SkyCoord(ra, dec, unit='deg').match_to_catalog_sky(ref)
    return float(np.median(d2d.arcsec))


# --- success ----------------------------------------------------------------

def test_success_stamps_and_corrects(tmp_path):
    members, refcat, xy = _make_exposure(tmp_path, n_det=2, offset=(2.0, 0.0))
    sol = align_exposure_group(members, refcat, config={})
    assert sol.status == 'SOLVED'
    for m in members:
        assert _cfp_algn(m.path).startswith('dof=')          # non-sentinel
        # corrected gwcs persisted and now maps sources onto the reference
        assert _reload_residual(m.path, xy[m.detector], refcat) < 0.05


def test_srcmask_preserved(tmp_path):
    members, refcat, _ = _make_exposure(tmp_path, n_det=2, srcmask=True)
    align_exposure_group(members, refcat, config={})
    for m in members:
        with fits.open(m.path) as h:
            assert 'SRCMASK' in h


def test_algn_bak_written(tmp_path):
    members, refcat, _ = _make_exposure(tmp_path, n_det=1)
    align_exposure_group(members, refcat, config={})
    with fits.open(members[0].path) as h:
        assert 'ALGN_BAK' in h          # align's own pre-align backup


def test_ignores_and_preserves_wcs_shift_bak(tmp_path):
    # wcs_shift runs before align and stashes the pre-*shift* WCS in WCS_BAK.
    # align must solve from the current (wcs_shift-corrected) meta.wcs — NOT
    # WCS_BAK — and leave WCS_BAK intact. Inject a far-off bogus WCS_BAK: if align
    # wrongly solved from it the footprint clip would starve -> NOT_ALIGNED.
    from campfire_pipeline.nircam.align.apply import (
        _serialize_gwcs_to_hdu, WCS_BAK_EXTNAME)
    members, refcat, _ = _make_exposure(tmp_path, n_det=1)
    bogus = make_persistable_wcs(ra_ref=90.0, dec_ref=-10.0)   # far from the frame
    bogus_hdu = _serialize_gwcs_to_hdu(bogus, name=WCS_BAK_EXTNAME)
    bogus_bytes = bytes(bogus_hdu.data)
    with fits.open(members[0].path) as h:
        h.append(bogus_hdu)
        h.writeto(members[0].path, overwrite=True)

    align_exposure_group(members, refcat, config={})

    assert _cfp_algn(members[0].path).startswith('dof=')  # solved from meta.wcs
    with fits.open(members[0].path) as h:
        assert 'ALGN_BAK' in h                            # align's backup written
        assert 'WCS_BAK' in h                             # wcs_shift's preserved
        assert bytes(h['WCS_BAK'].data) == bogus_bytes    # ... byte-for-byte


# --- NOT_ALIGNED ------------------------------------------------------------

def test_not_aligned_preserves_wcs(tmp_path):
    members, _, _ = _make_exposure(tmp_path, n_det=2, seed=3)
    from jwst.datamodels import ImageModel
    before = {}
    for m in members:
        mo = ImageModel(m.path)
        before[m.path] = tuple(float(v) for v in mo.meta.wcs(500.0, 700.0))
        mo.close()
    rng = np.random.default_rng(99)
    badref = Table({'RA': 80.0 + rng.uniform(-0.05, 0.05, 30),
                    'DEC': -30.0 + rng.uniform(-0.05, 0.05, 30)})
    sol = align_exposure_group(members, badref, config={})
    assert sol.status == 'NOT_ALIGNED'
    for m in members:
        assert _cfp_algn(m.path) == 'NOT_ALIGNED'
        mo = ImageModel(m.path)
        after = tuple(float(v) for v in mo.meta.wcs(500.0, 700.0))
        mo.close()
        assert np.allclose(after, before[m.path], atol=1e-12)   # WCS untouched


def test_not_aligned_stamps_the_rejected_attempt_not_the_earlier_solve(tmp_path):
    """A file re-solved to NOT_ALIGNED must not keep the counts and peak
    contrasts of the earlier SUCCESSFUL solve standing beside the rejection —
    they would read as provenance for the rejected attempt. Every key carries
    the rejected attempt's own value instead, UNDEF where it measured nothing."""
    from astropy.io import fits

    from campfire_pipeline.nircam.align.apply import (ALGN_DIAG_COMMENTS,
                                                      ALGN_UNDEF,
                                                      _ALGN_DIAG_KEYWORDS,
                                                      _hdr_num)
    members, refcat, _ = _make_exposure(tmp_path, n_det=2, seed=3)

    sol = align_exposure_group(members, refcat, config={})
    assert sol.status == 'SOLVED'
    measured = [k for k in ALGN_DIAG_COMMENTS
                if k != 'ALGNSTAL'
                and fits.getheader(members[0].path, 0).get(k) != ALGN_UNDEF]
    assert measured, 'expected the successful solve to record some diagnostics'

    # now force a rejection on the same files
    rng = np.random.default_rng(99)
    badref = Table({'RA': 80.0 + rng.uniform(-0.05, 0.05, 30),
                    'DEC': -30.0 + rng.uniform(-0.05, 0.05, 30)})
    rejected = align_exposure_group(members, badref, config={}, overwrite=True)
    assert rejected.status == 'NOT_ALIGNED'
    expected = {kw: _hdr_num((rejected.diagnostics or {}).get(k))
                for k, kw in _ALGN_DIAG_KEYWORDS.items()}
    expected['ALGNNREF'] = _hdr_num(rejected.n_refcat_in_footprint)
    expected['ALGNNMAT'] = 0
    for m in members:
        hdr = fits.getheader(m.path, 0)
        assert hdr['ALGNSTAL'] is True
        assert isinstance(hdr['ALGNNDET'], int) and hdr['ALGNNDET'] > 0
        for key, value in expected.items():
            assert hdr[key] == value, f'{key} does not describe the rejection'
        # the first solve's consensus peaks are not carried over: the
        # rejected attempt never reached a consensus
        for key in ('ALGNXPK', 'ALGNYPK', 'ALGNHBIN'):
            assert hdr[key] == ALGN_UNDEF, f'{key} kept a stale value'


def test_declined_gross_shift_is_recorded_on_the_rejected_header(tmp_path,
                                                                 monkeypatch):
    # The failure the gross-shift refinement fixed: one coincidental tight pair
    # at a 2"-off input WCS, and a correct but unrefined shift declined for
    # losing it. Forced back here (refinement off) to pin that such a rejection
    # says so in the header — the gross stage's tight-pair counts survive the
    # failed coarse pass instead of being blanked to UNDEF.
    from campfire_pipeline.nircam.align.histmatch import OffsetHistogramMatch
    monkeypatch.setattr(OffsetHistogramMatch, '_refine_gross_shift',
                        lambda self, tree, ref_xy, im_xy, gross: gross)
    members, refcat, _ = _make_exposure(tmp_path, n_det=2, offset=(2.0, 0.0))
    assert align_exposure_group(members, refcat,
                                config={}).status == 'NOT_ALIGNED'
    for m in members:
        hdr = fits.getheader(m.path, 0)
        assert hdr['CFP_ALGN'] == 'NOT_ALIGNED'
        assert hdr['ALGNGTB'] >= 1                       # tight pairs to lose
        assert hdr['ALGNGKR'] < 0.8                      # ... and lost: declined


# --- idempotency / overwrite ------------------------------------------------

def test_a_solution_without_a_fits_wcs_is_not_written(tmp_path, monkeypatch):
    """The header WCS is the one the archive records: it is never left behind."""
    from campfire_pipeline.imaging.align import apply
    from campfire_pipeline.imaging.manifest import compute_wcs_hash
    members, refcat, _ = _make_exposure(tmp_path)
    before = [compute_wcs_hash(m.path) for m in members]
    real = apply.model_io

    def failing(path):
        Model, _ = real(path)

        def update(model):
            raise ValueError('no fit')
        return Model, update
    monkeypatch.setattr(apply, 'model_io', failing)
    align_exposure_group(members, refcat, key='exp', config={})
    for m, wcs in zip(members, before):
        assert _cfp_algn(m.path) == 'NOT_ALIGNED'
        assert compute_wcs_hash(m.path) == wcs
        assert 'ALGN_BAK' not in [h.name for h in fits.open(m.path)]


def test_idempotent_skip(tmp_path):
    members, refcat, _ = _make_exposure(tmp_path, n_det=2)
    align_exposure_group(members, refcat, config={})
    mtimes = {m.path: os.path.getmtime(m.path) for m in members}
    sol = align_exposure_group(members, refcat, config={}, overwrite=False)
    assert sol.status == 'SKIPPED'
    assert all(os.path.getmtime(m.path) == mtimes[m.path] for m in members)


def test_not_aligned_reattempted_without_overwrite(tmp_path):
    # A rejected exposure is re-attempted on a normal re-run (no --overwrite) —
    # unlike a solved one, which is skipped — so the user can retune params and
    # try again without force-re-solving everything that already succeeded.
    members, _, _ = _make_exposure(tmp_path, n_det=2, seed=3)
    rng = np.random.default_rng(99)
    badref = Table({'RA': 80.0 + rng.uniform(-0.05, 0.05, 30),
                    'DEC': -30.0 + rng.uniform(-0.05, 0.05, 30)})
    assert align_exposure_group(members, badref, config={}).status == 'NOT_ALIGNED'
    # Re-run without overwrite: re-attempted (fails again here), NOT skipped.
    sol2 = align_exposure_group(members, badref, config={}, overwrite=False)
    assert sol2.status == 'NOT_ALIGNED'


def test_worker_survives_solve_crash(tmp_path, monkeypatch):
    # An unexpected solver error on one exposure must degrade it to NOT_ALIGNED
    # (surfaced + quarantined), never abort the whole field's align worker.
    members, refcat, _ = _make_exposure(tmp_path, n_det=2)
    import campfire_pipeline.nircam.align.apply as _a
    monkeypatch.setattr(_a, 'solve_exposure_group',
                        lambda *a, **k: (_ for _ in ()).throw(
                            RuntimeError("unexpected solver error")))
    sol = align_exposure_group(members, refcat, config={}, overwrite=True)
    assert sol.status == 'NOT_ALIGNED'
    for m in members:
        assert _cfp_algn(m.path) == 'NOT_ALIGNED'


def test_overwrite_does_not_double_correct(tmp_path):
    members, refcat, xy = _make_exposure(tmp_path, n_det=2, offset=(2.0, 0.0))
    align_exposure_group(members, refcat, config={})
    align_exposure_group(members, refcat, config={}, overwrite=True)
    for m in members:
        # a double-correction would leave ~2 arcsec; a correct re-solve ~0
        assert _reload_residual(m.path, xy[m.detector], refcat) < 0.05


def test_residual_gate_threads_from_config(tmp_path):
    # [<field>.align].max_residual_arcsec must reach the solve: a 0 gate rejects
    # every detector (any real residual is > 0), so the pool stamps NOT_ALIGNED
    # and the WCS stays untouched.
    members, refcat, _ = _make_exposure(tmp_path, n_det=2)
    sol = align_exposure_group(members, refcat,
                               config={'max_residual_arcsec': 0.0})
    assert sol.status == 'NOT_ALIGNED'
    for m in members:
        assert _cfp_algn(m.path) == 'NOT_ALIGNED'


# --- fine per-detector fit end-to-end ---------------------------------------

def test_fine_dof_recorded(tmp_path):
    # Detector 4 carries a 0.6" per-detector offset — large enough that after the
    # pooled coarse fit its residual survives above tolerance, so the gated fine
    # fit frees it (default ceiling rshift). match_radius=0.8 keeps its sources
    # matchable at that offset.
    members, refcat, _ = _make_exposure(
        tmp_path, n_det=5, offset=(2.0, 0.0), per_det_extra={4: (0.0, 0.6)})
    align_exposure_group(members, refcat,
                         config={'tolerance': 0.15, 'match_radius': 0.8})
    # detector 4 (nrcb1)'s 0.6" offset trips tolerance; the gated fine fit frees
    # it (default ceiling rshift). The fit is per-detector, not a global re-fit,
    # so unperturbed good detectors keep the pooled coarse attitude.
    assert 'dof=rshift' in _cfp_algn(members[4].path)
    assert any('dof=coarse' in _cfp_algn(m.path) for m in members[:4])


# --- diagnostics (ALGNCAT + ALGN* keywords) ---------------------------------

def test_algncat_written_and_matches_the_written_wcs(tmp_path):
    # The per-source catalog exists so overlapping exposures can be cross-checked
    # WITHOUT drizzling: its ra/dec must therefore be the positions the file's own
    # (corrected) WCS gives, and its rows must line up with the detections.
    from campfire_pipeline.nircam.align.apply import ALGNCAT_EXTNAME
    from jwst.datamodels import ImageModel
    members, refcat, _ = _make_exposure(tmp_path, n_det=2, offset=(2.0, 0.0))
    sol = align_exposure_group(members, refcat, config={})
    assert sol.status == 'SOLVED'

    by_det = {d.detector: d for d in sol.detectors}
    for m in members:
        with fits.open(m.path) as h:
            assert ALGNCAT_EXTNAME in h
            cat = Table(h[ALGNCAT_EXTNAME].data)
        assert len(cat) == by_det[m.detector].n_detected > 0
        assert int(np.count_nonzero(cat['matched'])) == by_det[m.detector].n_matched
        mo = ImageModel(m.path)
        ra, dec = mo.meta.wcs(np.asarray(cat['x'], float),
                             np.asarray(cat['y'], float))
        mo.close()
        assert np.allclose(ra, cat['ra'], atol=1e-9)
        assert np.allclose(dec, cat['dec'], atol=1e-9)
        # matched rows carry the refcat position (values, not indices) and the
        # separation that got them accepted; unmatched rows carry neither.
        got = cat['matched'].astype(bool)
        assert np.all(np.isfinite(cat['ref_ra'][got]))
        assert np.all(np.isnan(cat['ref_ra'][~got]))
        assert np.all(cat['sep_arcsec'][got] <= 0.5)


def test_algn_diag_keywords_all_present(tmp_path):
    from campfire_pipeline.nircam.align.apply import ALGN_DIAG_COMMENTS
    members, refcat, _ = _make_exposure(tmp_path, n_det=2)
    align_exposure_group(members, refcat, config={})
    with fits.open(members[0].path) as h:
        hdr = h[0].header
        # every key present (unmeasured ones carry the UNDEF sentinel, never a
        # missing card — silence would let a re-solve leave a stale number)
        for key, comment in ALGN_DIAG_COMMENTS.items():
            assert key in hdr, key
            assert hdr.comments[key] == comment
        assert hdr['ALGNNDET'] > 0
        assert hdr['ALGNNREF'] > 0
        assert hdr['ALGNSTAL'] is False


def test_algnver_records_the_code_that_solved_or_rejected(tmp_path, monkeypatch):
    """#566: CMPFRVER is the process phase's version; align, re-run later, records
    its own in ALGNVER on every outcome — solved, rejected, and a solve that
    raised — and a re-solve replaces it."""
    from campfire_pipeline.nircam.align import apply
    members, refcat, _ = _make_exposure(tmp_path, n_det=2, seed=3)

    assert align_exposure_group(members, refcat, config={
        '_reduction_version': '9.9.9+solved'}).status == 'SOLVED'
    assert all(fits.getheader(m.path, 0)['ALGNVER'] == '9.9.9+solved' for m in members)

    rng = np.random.default_rng(99)
    badref = Table({'RA': 80.0 + rng.uniform(-0.05, 0.05, 30),
                    'DEC': -30.0 + rng.uniform(-0.05, 0.05, 30)})
    assert align_exposure_group(members, badref, overwrite=True, config={
        '_reduction_version': '9.9.9+rejected'}).status == 'NOT_ALIGNED'
    assert all(fits.getheader(m.path, 0)['ALGNVER'] == '9.9.9+rejected' for m in members)

    def boom(*a, **k):
        raise RuntimeError('solver blew up')
    monkeypatch.setattr(apply, 'solve_exposure_group', boom)
    assert align_exposure_group(members, refcat, overwrite=True, config={
        '_reduction_version': '9.9.9+raised'}).status == 'NOT_ALIGNED'
    assert all(fits.getheader(m.path, 0)['ALGNVER'] == '9.9.9+raised' for m in members)


@pytest.mark.slow
def test_algncat_replaced_not_accumulated_on_overwrite(tmp_path):
    from campfire_pipeline.nircam.align.apply import ALGNCAT_EXTNAME
    members, refcat, _ = _make_exposure(tmp_path, n_det=2)
    align_exposure_group(members, refcat, config={})
    align_exposure_group(members, refcat, config={}, overwrite=True)
    align_exposure_group(members, refcat, config={}, overwrite=True)
    for m in members:
        with fits.open(m.path) as h:
            assert [x.name for x in h].count(ALGNCAT_EXTNAME) == 1


def test_not_aligned_rerun_marks_algncat_stale(tmp_path):
    # A NOT_ALIGNED re-run keeps the WCS it already had, so a previous solve's
    # ALGNCAT no longer describes it. The extension is left in place (dropping it
    # would dangle the datamodel's extra_fits reference) and flagged instead.
    from campfire_pipeline.nircam.align.apply import ALGNCAT_EXTNAME
    members, refcat, _ = _make_exposure(tmp_path, n_det=2, seed=3)
    assert align_exposure_group(members, refcat, config={}).status == 'SOLVED'
    with fits.open(members[0].path) as h:
        assert h[0].header['ALGNSTAL'] is False

    rng = np.random.default_rng(99)
    badref = Table({'RA': 80.0 + rng.uniform(-0.05, 0.05, 30),
                    'DEC': -30.0 + rng.uniform(-0.05, 0.05, 30)})
    sol = align_exposure_group(members, badref, config={}, overwrite=True)
    assert sol.status == 'NOT_ALIGNED'
    for m in members:
        with fits.open(m.path) as h:
            assert h[0].header['ALGNSTAL'] is True
            assert ALGNCAT_EXTNAME in h        # kept, but flagged as stale


# --- stored detections, and applying a visit-tie map -------------------------

def test_a_resolve_reuses_the_stored_detections(tmp_path, monkeypatch):
    import campfire_pipeline.nircam.align.apply as apply_mod

    members, refcat, _ = _make_exposure(tmp_path, n_det=1)
    calls = []
    real = apply_mod.detect_sources
    monkeypatch.setattr(apply_mod, 'detect_sources',
                        lambda *a, **k: (calls.append(1), real(*a, **k))[1])
    first = align_exposure_group(members, refcat, config={})
    assert first.status == 'SOLVED' and len(calls) == 1
    with fits.open(members[0].path) as hdul:
        assert hdul['ALGNCAT'].header['DETFP']
        x0 = np.array(hdul['ALGNCAT'].data['x'], dtype=float)
        wcs0 = fits.getheader(members[0].path, 'SCI')['CRVAL1']

    # same pixels, same settings: no detection, same answer
    again = align_exposure_group(members, refcat, config={}, overwrite=True)
    assert again.status == 'SOLVED' and len(calls) == 1
    with fits.open(members[0].path) as hdul:
        assert np.array_equal(np.array(hdul['ALGNCAT'].data['x'], dtype=float), x0)
    assert fits.getheader(members[0].path, 'SCI')['CRVAL1'] == pytest.approx(
        wcs0, abs=1e-10)

    # a detection setting changed: detect again
    align_exposure_group(members, refcat, config={'snr_min': 12.0}, overwrite=True)
    assert len(calls) == 2
    # the pixels changed (a process step re-ran): detect again
    with fits.open(members[0].path, mode='update') as hdul:
        hdul[0].header['CFP_BKG'] = '2026-11-25T00:00:00'
    align_exposure_group(members, refcat, config={'snr_min': 12.0}, overwrite=True)
    assert len(calls) == 3


def test_apply_tie_map_moves_the_wcs_by_the_map(tmp_path):
    from campfire_pipeline.nircam.align import tiemap
    from campfire_pipeline.nircam.align.apply import apply_tie_map
    from jwst.datamodels import ImageModel

    members, refcat, _ = _make_exposure(tmp_path, n_det=1)
    align_exposure_group(members, refcat, config={'_refcat_hash': 'old00000'})
    path = members[0].path
    with fits.open(path) as hdul:
        before = Table(hdul['ALGNCAT'].data)
        bak = hdul['ALGN_BAK'].data.copy()
    with ImageModel(path) as model:
        wcs_before = model.meta.wcs
        xg, yg = np.meshgrid(np.linspace(0, 1023, 5), np.linspace(0, 2047, 5))
        ra0, dec0 = wcs_before(xg.ravel(), yg.ravel())

    m = dict(ra0=80.0, dec0=-30.0, rac=float(np.mean(ra0)), decc=float(np.mean(dec0)),
             dx=7.5, dy=-3.25, xx=0.8, xy=-0.4, yx=0.3, yy=-0.6)
    apply_tie_map(path, m, refcat_hash='new11111')

    want_ra, want_dec = tiemap.apply_to_sky(ra0, dec0, m)
    with ImageModel(path) as model:
        ra1, dec1 = model.meta.wcs(xg.ravel(), yg.ravel())
    err = np.hypot((ra1 - want_ra) * _COSD, dec1 - want_dec) * 3.6e6
    assert err.max() < 0.01                                    # mas
    moved = np.hypot((ra1 - ra0) * _COSD, dec1 - dec0) * 3.6e6
    assert moved.min() > 5.0

    hdr = fits.getheader(path, 0)
    assert hdr['ALGNTIED'] is True and hdr['ALGNSTAL'] is False
    assert hdr['CFP_ALGN'].endswith('rc=new11111') and 'old00000' not in hdr['CFP_ALGN']
    with fits.open(path) as hdul:
        after = Table(hdul['ALGNCAT'].data)
        assert np.array_equal(hdul['ALGN_BAK'].data, bak)      # pre-align WCS kept
        assert [h.name for h in hdul].count('ALGNCAT') == 1
    # the stored detections are untouched; their sky positions follow the map
    assert np.array_equal(after['x'], before['x'])
    tra, tdec = tiemap.apply_to_sky(before['ra'], before['dec'], m)
    assert np.max(np.hypot((after['ra'] - tra) * _COSD, after['dec'] - tdec)) * 3.6e6 < 0.01

    # the map is recorded, and a second map REPLACES it: the result is the
    # per-visit fit with the second map, however many ties came before
    assert tiemap.map_from_header(hdr) == m
    m2 = dict(m, dx=-1.0, dy=2.0, xx=0.0, yy=0.1)
    apply_tie_map(path, m2, refcat_hash='new11111')
    want_ra, want_dec = tiemap.apply_to_sky(ra0, dec0, m2)
    with ImageModel(path) as model:
        ra2, dec2 = model.meta.wcs(xg.ravel(), yg.ravel())
    assert np.max(np.hypot((ra2 - want_ra) * _COSD, dec2 - want_dec)) * 3.6e6 < 0.01
    # read back for the next tie at the pre-tie positions
    from campfire_pipeline.nircam.align import tie
    e = tie.read_exposure(path, snr_min=0.0, untie=True)
    assert e['tie_map'] == m2
    k = np.asarray(before['snr']) > 0.0
    assert np.max(np.hypot((e['ra'] - before['ra'][k]) * _COSD,
                           e['dec'] - before['dec'][k])) * 3.6e6 < 0.01

    # a fresh solve starts from the pre-align WCS again and clears the flag
    align_exposure_group(members, refcat, config={}, overwrite=True)
    assert fits.getheader(path, 0)['ALGNTIED'] is False
    assert tie.read_exposure(path, snr_min=0.0)['tie_map'] is None


def test_restore_prealign_undoes_the_alignment(tmp_path):
    # What an exposure gets when its tie map cannot be applied (#735): the WCS
    # it had before align, NOT_ALIGNED, and its detections kept for the retry.
    from campfire_pipeline.imaging.align.apply import restore_prealign

    members, refcat, xy = _make_exposure(tmp_path, n_det=1)
    path = members[0].path
    before = _reload_residual(path, xy['nrca1'], refcat)
    align_exposure_group(members, refcat, config={'_refcat_hash': 'old00000'})
    assert _reload_residual(path, xy['nrca1'], refcat) < 0.02 < before
    with fits.open(path) as hdul:
        detections = Table(hdul['ALGNCAT'].data)
        srcmask = hdul['SRCMASK'].data.copy()

    restore_prealign(path, version='1.2.3')
    assert _cfp_algn(path) == cfp.NOT_ALIGNED
    assert _reload_residual(path, xy['nrca1'], refcat) == pytest.approx(before, abs=1e-6)
    with fits.open(path) as hdul:
        hdr = hdul[0].header
        assert hdr['ALGNSTAL'] is True and hdr['ALGNTIED'] is False
        assert hdr['ALGNVER'] == '1.2.3'
        assert np.array_equal(Table(hdul['ALGNCAT'].data)['x'], detections['x'])
        assert np.array_equal(hdul['SRCMASK'].data, srcmask)
        assert 'ALGN_BAK' in hdul
    # the next run solves it again, without --overwrite
    align_exposure_group(members, refcat, config={'_refcat_hash': 'old00000'})
    assert _cfp_algn(path) != cfp.NOT_ALIGNED
    assert _reload_residual(path, xy['nrca1'], refcat) < 0.02


def test_detection_fingerprint_follows_diagonal_striping():
    """The optional diagonal-striping step changes the pixels, so detections
    stored before it ran are not reused; exposures without it are unaffected."""
    from campfire_pipeline.nircam.align import apply as apply_mod
    cfg = {'snr_min': 5.0}
    base = {'CFP_DET1': 'a', 'CFP_BKG': 'b'}
    fp = apply_mod._detect_fingerprint(base, cfg)
    assert fp == apply_mod._detect_fingerprint(dict(base), cfg)
    assert fp != apply_mod._detect_fingerprint({**base, 'CFP_DIAG': 'c'}, cfg)


def test_detection_fingerprint_follows_the_positions_version(monkeypatch):
    """Detections stored before the centering changed are made again."""
    from campfire_pipeline.imaging.refcat import extract
    from campfire_pipeline.nircam.align import apply as apply_mod
    fp = apply_mod._detect_fingerprint({}, {})
    monkeypatch.setattr(extract, 'POSITIONS_VERSION', extract.POSITIONS_VERSION - 1)
    assert fp != apply_mod._detect_fingerprint({}, {})
