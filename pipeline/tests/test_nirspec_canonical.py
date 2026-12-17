"""Tests for the NIRSpec canonical spectrum-exposure primitives (issue #212).

Uses synthetic single-slit FITS (mimicking a MultiSlitModel: PRIMARY + per-slit
SCI/ERR/DQ/VAR_* with EXTVER=1 + an ASDF blob) and a FakeModel whose .save()
drops non-schema HDUs — the exact behaviour the real DataModel.save() has and
that save_canonical must work around. The PR-3 gate validated the real-jwst end
of this (Spec3Pipeline ignores the appended HDUs); these tests lock the FITS
plumbing: revert round-trip, preserve-across-save, replace-or-append.
"""

import numpy as np
import pytest
from astropy.io import fits

from campfire_pipeline.nirspec import canonical as C


def _slit_fits(path, sci=None, extras=None, **cards):
    """Write a synthetic single-slit canonical-like FITS file."""
    rng = np.arange(12, dtype='f4').reshape(3, 4)
    prim = fits.PrimaryHDU()
    prim.header['INSTRUME'] = 'NIRSPEC'
    for k, v in cards.items():
        prim.header[k] = v
    hdus = [prim]
    arrays = {
        'SCI': rng if sci is None else sci,
        'ERR': rng * 0.1,
        'DQ': np.zeros((3, 4), dtype='i4'),
        'VAR_RNOISE': rng * 0.01,
        'VAR_POISSON': rng * 0.02,
        'VAR_FLAT': rng * 0.03,
    }
    for name, data in arrays.items():
        h = fits.ImageHDU(np.asarray(data), name=name)
        h.ver = 1
        hdus.append(h)
    # ASDF blob (datamodels write this last); restore/save must tolerate it.
    asdf = fits.BinTableHDU.from_columns(
        [fits.Column(name='ASDF_METADATA', format='B', array=np.zeros(4, 'u1'))])
    asdf.name = 'ASDF'
    hdus.append(asdf)
    for h in (extras or []):
        hdus.append(h)
    fits.HDUList(hdus).writeto(str(path), overwrite=True)
    return str(path)


class FakeModel:
    """Stand-in for a jwst MultiSlitModel: .save() writes only the schema HDUs
    (PRIMARY + slit exts + ASDF), dropping any custom non-schema HDUs — exactly
    like DataModel.save()."""
    def __init__(self, src_path):
        self._src = src_path

    def save(self, path):
        with fits.open(self._src, memmap=False) as hdul:
            keep = fits.HDUList([h.copy() for h in hdul if not C.is_custom_hdu(h)])
        keep.writeto(path, overwrite=True)


# --- helpers ---------------------------------------------------------------

def test_read_slit_arrays(tmp_path):
    p = _slit_fits(tmp_path / 'c.fits')
    arrs = C.read_slit_arrays(p)
    assert set(arrs) == set(C.SLIT_ARRAY_EXTS)            # VAR_FLAT excluded
    assert arrs['SCI'].shape == (3, 4)
    assert arrs['SCI'][0, 0] == 0 and arrs['SCI'][-1, -1] == 11


def test_read_slit_arrays_with_prefix(tmp_path):
    pre = C.make_prefixed_hdus({'VAR_POISSON': np.full((3, 4), 7.0, 'f4')}, C.PRE_BKGSUB_PREFIX)
    p = _slit_fits(tmp_path / 'c.fits', extras=pre)
    arrs = C.read_slit_arrays(p, exts=('VAR_POISSON', 'VAR_RNOISE'), prefix=C.PRE_BKGSUB_PREFIX)
    assert set(arrs) == {'VAR_POISSON'} and np.all(arrs['VAR_POISSON'] == 7.0)   # VAR_RNOISE copy absent


def test_background_variance_keeps_the_frames_own():
    """The subtracted frames' noise is left out: a pattern fixed to the detector pixel cancels in
    the difference, and the frame's own variance matches the differences' scatter."""
    from types import SimpleNamespace
    from campfire_pipeline.nirspec.stage2 import background_variance
    one = np.ones((2, 3))
    sci = SimpleNamespace(var_poisson=1.0 * one, var_rnoise=0.5 * one, var_flat=0.1 * one)
    b1 = SimpleNamespace(var_poisson=2.0 * one, var_rnoise=1.0 * one)
    b2 = SimpleNamespace(var_poisson=4.0 * one, var_rnoise=np.where(one > 0, np.nan, 0))
    vp, vr, err = background_variance(sci, [b1, b2])
    assert np.allclose(vp, 1.0) and np.allclose(vr, 0.5)
    assert np.allclose(err, np.sqrt(1.0 + 0.5 + 0.1))


def test_make_prefixed_hdus():
    arrays = {'SCI': np.ones((2, 2)), 'DQ': np.zeros((2, 2), 'i4')}
    hdus = C.make_prefixed_hdus(arrays, C.PRE_BKGSUB_PREFIX)
    names = sorted(h.name for h in hdus)
    assert names == ['PRE_BKGSUB_DQ', 'PRE_BKGSUB_SCI']
    assert all(h.ver == 1 for h in hdus)


def test_make_prefixed_hdus_skips_empty_and_none():
    # ResampleSpecStep leaves the slit DQ unallocated (shape (0,)); it must NOT
    # become a real extension (it would desync from the data array and break
    # consumers that mask with `dq == 0`). None is likewise skipped.
    arrays = {'SCI': np.ones((3, 4)), 'DQ': np.array([], dtype='uint32'), 'ERR': None}
    hdus = C.make_prefixed_hdus(arrays, C.S2D_BKGSUB_PREFIX)
    assert [h.name for h in hdus] == ['S2D_BKGSUB_SCI']


def test_is_custom_hdu(tmp_path):
    p = _slit_fits(tmp_path / 'c.fits',
                   extras=[fits.ImageHDU(np.zeros((2, 2)), name='S2D_SCI')])
    with fits.open(p) as hdul:
        customs = {h.name for h in hdul if C.is_custom_hdu(h)}
    assert customs == {'S2D_SCI'}                         # not SCI/ERR/ASDF


# --- append_extras ---------------------------------------------------------

def test_append_extras_adds_hdu_and_card(tmp_path):
    p = _slit_fits(tmp_path / 'c.fits')
    C.append_extras(p, extra_hdus=[fits.ImageHDU(np.full((3, 4), 7.0), name='S2D_SCI')],
                    header_updates={'CFP_S2D': ('t', 'campfire: s2d')})
    with fits.open(p) as hdul:
        assert hdul[0].header['CFP_S2D'] == 't'
        assert np.all(hdul['S2D_SCI'].data == 7.0)
        assert np.array_equal(hdul['SCI'].data, np.arange(12).reshape(3, 4))  # live unchanged


def test_append_extras_replaces_same_name(tmp_path):
    p = _slit_fits(tmp_path / 'c.fits',
                   extras=[fits.ImageHDU(np.ones((3, 4)), name='S2D_SCI')])
    C.append_extras(p, extra_hdus=[fits.ImageHDU(np.full((3, 4), 9.0), name='S2D_SCI')])
    with fits.open(p) as hdul:
        s2d = [h for h in hdul if (h.name or '') == 'S2D_SCI']
        assert len(s2d) == 1 and np.all(s2d[0].data == 9.0)   # replaced, not duplicated


# --- save_canonical: preserve customs across the model.save() drop ----------

def test_save_canonical_preserves_existing_customs(tmp_path):
    # Existing canonical carries an S2D_SCI view from stage2a's resample.
    p = _slit_fits(tmp_path / 'c.fits', extras=[
        fits.ImageHDU(np.full((3, 4), 5.0), name='S2D_SCI')])
    model = FakeModel(p)  # its .save() would drop S2D_SCI
    # stage2b re-saves the (bkgsub) model and attaches PRE_BKGSUB_* + S2D_BKGSUB_*.
    pre = C.make_prefixed_hdus({'SCI': np.full((3, 4), 1.0)}, C.PRE_BKGSUB_PREFIX)
    s2db = [fits.ImageHDU(np.full((3, 4), 2.0), name='S2D_BKGSUB_SCI')]
    C.save_canonical(model, p, extra_hdus=pre + s2db,
                     header_updates={'CFP_BKG': ('t', 'campfire: bkgsub')})
    with fits.open(p) as hdul:
        names = [h.name for h in hdul]
        assert 'S2D_SCI' in names          # preserved from stage2a
        assert 'PRE_BKGSUB_SCI' in names   # new revert array
        assert 'S2D_BKGSUB_SCI' in names   # new bkgsub view
        assert hdul[0].header['CFP_BKG'] == 't'
        assert np.all(hdul['S2D_SCI'].data == 5.0)
        assert np.all(hdul['PRE_BKGSUB_SCI'].data == 1.0)


def test_save_canonical_extra_wins_over_preserved(tmp_path):
    # Existing S2D_SCI must be overwritten when stage2b passes a fresh one.
    p = _slit_fits(tmp_path / 'c.fits', extras=[
        fits.ImageHDU(np.full((3, 4), 5.0), name='S2D_SCI')])
    model = FakeModel(p)
    C.save_canonical(model, p, extra_hdus=[fits.ImageHDU(np.full((3, 4), 8.0), name='S2D_SCI')])
    with fits.open(p) as hdul:
        s2d = [h for h in hdul if (h.name or '') == 'S2D_SCI']
        assert len(s2d) == 1 and np.all(s2d[0].data == 8.0)


def test_save_canonical_drops_customs_without_preservation_flag(tmp_path):
    p = _slit_fits(tmp_path / 'c.fits', extras=[
        fits.ImageHDU(np.full((3, 4), 5.0), name='S2D_SCI')])
    C.save_canonical(FakeModel(p), p, preserve_existing_custom=False)
    with fits.open(p) as hdul:
        assert 'S2D_SCI' not in [h.name for h in hdul]   # dropped (model.save behaviour)


# --- restore_pre_bkgsub round-trip -----------------------------------------

def test_restore_pre_bkgsub_round_trip(tmp_path):
    cal_sci = np.arange(12, dtype='f4').reshape(3, 4)
    bkgsub_sci = cal_sci - 100.0
    # Canonical in the bkgsub'd state: live SCI = bkgsub, revert arrays = cal,
    # plus a stale bkgsub view + state cards.
    pre_hdus = C.make_prefixed_hdus(
        {'SCI': cal_sci, 'ERR': cal_sci * 0.1, 'DQ': np.zeros((3, 4), 'i4'),
         'VAR_RNOISE': cal_sci * 0.01, 'VAR_POISSON': cal_sci * 0.02},
        C.PRE_BKGSUB_PREFIX)
    p = _slit_fits(tmp_path / 'c.fits', sci=bkgsub_sci,
                   extras=pre_hdus + [fits.ImageHDU(bkgsub_sci, name='S2D_BKGSUB_SCI'),
                                      fits.ImageHDU(cal_sci, name='S2D_SCI')],
                   CFP_BKG='t', CFP_S2D='t', CFP_CAL='t', BKGNODS='1,3', BKGOVR=True)
    assert C.has_pre_bkgsub(p)
    C.restore_pre_bkgsub(p)
    with fits.open(p) as hdul:
        assert np.array_equal(hdul['SCI'].data, cal_sci)      # live restored to cal
        names = [h.name for h in hdul]
        assert not any(n.startswith('PRE_BKGSUB') for n in names)   # revert dropped
        assert 'S2D_BKGSUB_SCI' not in names                  # stale bkgsub view dropped
        assert 'S2D_SCI' in names                             # un-bkgsub view kept
        assert 'CFP_BKG' not in hdul[0].header and 'CFP_S2D' not in hdul[0].header
        assert 'CFP_CAL' in hdul[0].header                    # cal state card kept
        assert 'BKGNODS' not in hdul[0].header and 'BKGOVR' not in hdul[0].header


def test_restore_pre_bkgsub_raises_without_revert(tmp_path):
    p = _slit_fits(tmp_path / 'c.fits')
    assert not C.has_pre_bkgsub(p)
    with pytest.raises(RuntimeError):
        C.restore_pre_bkgsub(p)


# --- CFSCHEMA canonical format-version keyword ------------------------------

def test_schema_version_card_shape():
    card = C.schema_version_card()
    assert set(card) == {C.SCHEMA_VERSION_KEYWORD}
    val, comment = card[C.SCHEMA_VERSION_KEYWORD]
    assert val == C.CANONICAL_SCHEMA_VERSION and isinstance(val, int)
    assert isinstance(comment, str) and comment


def test_read_schema_version_missing_is_one(tmp_path):
    # A canonical with no CFSCHEMA predates the keyword but is byte-format
    # identical to a v1 file, so it reads back as 1 (not 0/None).
    p = _slit_fits(tmp_path / 'c.fits')
    assert C.read_schema_version(p) == 1


def test_read_schema_version_explicit(tmp_path):
    p = _slit_fits(tmp_path / 'c.fits', CFSCHEMA=2)
    assert C.read_schema_version(p) == 2
    # also accepts an already-open header
    with fits.open(p) as hdul:
        assert C.read_schema_version(hdul[0].header) == 2


def test_finalize_canonical_stamps_schema_version(tmp_path, monkeypatch):
    # _finalize_canonical promotes Spec2's `_cal.fits` to the bare canonical and
    # is the single birth chokepoint where CFSCHEMA must be stamped (alongside
    # CFP_CAL + provenance cards). Operates on cwd-relative paths.
    from campfire_pipeline.nirspec.stage2 import _finalize_canonical
    monkeypatch.chdir(tmp_path)
    _slit_fits(tmp_path / 'foo_1_123_cal.fits')          # the Spec2 cal product
    cards = [('STKSHFIL', 'stuck.fits', 'Stuck shutter file name')]
    out = _finalize_canonical('foo_1_123', cards)
    assert out == 'foo_1_123.fits'
    assert not (tmp_path / 'foo_1_123_cal.fits').exists()  # renamed in place
    with fits.open(tmp_path / 'foo_1_123.fits') as hdul:
        hdr = hdul[0].header
        assert hdr['CFSCHEMA'] == C.CANONICAL_SCHEMA_VERSION   # birth stamp
        assert hdr.comments['CFSCHEMA'] == C.SCHEMA_VERSION_COMMENT
        assert 'CFP_CAL' in hdr                                # state anchor
        assert hdr['STKSHFIL'] == 'stuck.fits'                 # provenance card
    assert C.read_schema_version(tmp_path / 'foo_1_123.fits') == C.CANONICAL_SCHEMA_VERSION


# --- stage2b skip-check is rectify-aware (#225 review regression guard) -------

def test_bkgsub_group_done_rectify_aware(tmp_path):
    from campfire_pipeline.nirspec.stage2 import _bkgsub_group_done

    def mk(name, **cards):
        return _slit_fits(tmp_path / name, **cards)

    # Not processed at all -> not done.
    p_none = mk('none.fits')
    assert _bkgsub_group_done(p_none, rectify=False) is False
    assert _bkgsub_group_done(p_none, rectify=True) is False

    # Subtracted (timestamp), but no rectified s2d view yet: done only when
    # rectify is NOT requested. This is the bug the #225 review caught — gating
    # on CFP_BKG alone would have skipped a rectify=False->True re-run.
    p_bkg = mk('bkg.fits', CFP_BKG='2026-01-01T00:00:00')
    assert _bkgsub_group_done(p_bkg, rectify=False) is True
    assert _bkgsub_group_done(p_bkg, rectify=True) is False

    # Subtracted + s2d view present: done either way.
    p_both = mk('both.fits', CFP_BKG='2026-01-01T00:00:00', CFP_S2D='2026-01-01T00:00:00')
    assert _bkgsub_group_done(p_both, rectify=True) is True

    # Terminal markers never get a bkgsub s2d view -> done regardless of rectify.
    for i, marker in enumerate(('skipped:nods=1', 'excluded:override')):
        p = mk(f'term{i}.fits', CFP_BKG=marker)
        assert _bkgsub_group_done(p, rectify=True) is True
        assert _bkgsub_group_done(p, rectify=False) is True


# --- background-nod provenance cards -----------------------------------------

def test_bkg_nods_cards():
    assert C.bkg_nods_cards([2, 3], overridden=False) == {
        'BKGNODS': ('2,3', 'nods subtracted as background (stage 2b)'),
        'BKGOVR': (False, 'background nods set by an override'),
        'BKGAUTO': (False, 'override chosen automatically'),
        'BKGWHY': ('', 'why the override, or a flag')}
    assert C.bkg_nods_cards([1], overridden=True)['BKGNODS'][0] == '1'
    assert C.bkg_nods_cards([1], overridden=True, auto=True)['BKGAUTO'][0] is True
    assert C.bkg_nods_cards([1], overridden=False, auto=True)['BKGAUTO'][0] is False
    assert C.bkg_nods_cards([], overridden=True)['BKGNODS'][0] == 'excluded'
    why = 'neighbor 634547 at 0.031 of background'
    assert C.bkg_nods_cards([2], overridden=True, auto=True, why=why)['BKGWHY'][0] == why
    flag = 'every background exposure: ' + why                    # partners kept, the nod flagged
    assert C.bkg_nods_cards([2, 3], overridden=False, why=flag)['BKGWHY'][0] == flag[:68]
    assert C.bkg_nods_cards([2, 3], overridden=False, why='')['BKGWHY'][0] == ''


# --- what stage 3 writes into the file (write_stage3) ------------------------

def _subtracted(tmp_path, live_dq, pre_dq):
    pre = C.make_prefixed_hdus({'SCI': np.zeros((3, 4), 'f4'), 'DQ': pre_dq}, C.PRE_BKGSUB_PREFIX)
    p = _slit_fits(tmp_path / 'c.fits', extras=pre, CFP_BKG='t')
    with fits.open(p, mode='update') as h:
        h['DQ'].data = live_dq
    return p


def test_write_stage3_round_trip_and_clear(tmp_path):
    live = np.array([[0, 1, 0, 4]] * 3, 'i4')          # DO_NOT_USE and another bit already set
    pre = np.array([[0, 0, 2, 0]] * 3, 'i4')
    p = _subtracted(tmp_path, live, pre)
    nod = np.zeros((3, 4), bool); nod[0, 0] = nod[1, 3] = True
    frame = np.zeros((3, 4), bool); frame[2, 2] = True
    pred = np.arange(12, dtype='f4').reshape(3, 4) * 1e-3
    C.write_stage3(p, nod_outliers=nod, frame_outliers=frame, bar_offset=-0.012,
                   contam=dict(planes={'NOD': pred, 'NODMASK': pred / 10}, kappa=1.0, state='subtracted'))
    with fits.open(p) as h:
        assert np.array_equal(h['DQ'].data & C.OUTLIER_BIT > 0, nod)
        assert np.array_equal(h['DQ'].data & ~C.OUTLIER_BIT, live)          # the other bits untouched
        assert np.array_equal(h['PRE_BKGSUB_DQ'].data & C.OUTLIER_BIT > 0, frame)
        assert h[0].header['BAROFFS'] == -0.012 and h[0].header['CFOUTL']
        assert h[0].header['CFSCHEMA'] == C.CANONICAL_SCHEMA_VERSION      # a file born at v1 now holds v2
    c = C.read_contam(p)
    assert np.array_equal(c['planes']['NOD'], pred) and c['kappa'] == 1.0 and c['state'] == 'subtracted'
    # a second write replaces the flags, it does not add to them
    C.write_stage3(p, nod_outliers=np.zeros((3, 4), bool))
    with fits.open(p) as h:
        assert not np.any(h['DQ'].data & C.OUTLIER_BIT) and 'CONTAM' not in h and 'BAROFFS' not in h[0].header
    assert C.clear_stage3(p)
    with fits.open(p) as h:
        assert np.array_equal(h['DQ'].data, live) and np.array_equal(h['PRE_BKGSUB_DQ'].data, pre)
        assert not any(k in h[0].header for k in C.STAGE3_CARDS)
    assert not C.clear_stage3(p)                       # nothing left: the file is not rewritten


def test_restore_pre_bkgsub_drops_what_stage_3_wrote(tmp_path):
    p = _subtracted(tmp_path, np.zeros((3, 4), 'i4'), np.zeros((3, 4), 'i4'))
    frame = np.ones((3, 4), bool)
    C.write_stage3(p, frame_outliers=frame, bar_offset=0.01,
                   contam=dict(planes={'NOD': np.ones((3, 4)), 'NODMASK': np.ones((3, 4))}, kappa=1.0))
    C.restore_pre_bkgsub(p)
    with fits.open(p) as h:
        assert not np.any(h['DQ'].data & C.OUTLIER_BIT)    # the frame's flags do not come back as live ones
        assert 'CONTAM' not in h and not any(k in h[0].header for k in C.STAGE3_CARDS)


def test_write_stage3_refuses_flags_off_the_cutout(tmp_path):
    p = _subtracted(tmp_path, np.zeros((3, 4), 'i4'), np.zeros((3, 4), 'i4'))
    with pytest.raises(ValueError, match='flags'):
        C.write_stage3(p, nod_outliers=np.zeros((2, 4), bool))
    with pytest.raises(ValueError, match='unknown planes'):
        C.write_stage3(p, contam=dict(planes={'XYZ': np.zeros((3, 4))}))


def test_content_time_ignores_stage_3_writes(tmp_path):
    """Stage 3's writes leave a canonical's content time where they found it; any other write moves it."""
    import os
    p = _subtracted(tmp_path, np.zeros((3, 4), np.uint32), np.zeros((3, 4), np.uint32))
    os.utime(p, (1000.0, 1000.0))
    assert C.content_time(p) == 1000.0
    C.write_stage3(p, nod_outliers=np.zeros((3, 4), bool), bar_offset=0.01)
    assert os.path.getmtime(p) > 1000.0 and C.content_time(p) == 1000.0
    C.clear_stage3(p)
    C.write_stage3(p, nod_outliers=np.ones((3, 4), bool))
    assert C.content_time(p) == 1000.0
    os.utime(p, (5000.0, 5000.0))                   # anything else rewrote the file
    assert C.content_time(p) == 5000.0
    C.write_stage3(p, nod_outliers=np.zeros((3, 4), bool))
    assert C.content_time(p) == 5000.0
