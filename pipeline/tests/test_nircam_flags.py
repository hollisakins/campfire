"""The combine keeps what it adds to an exposure in a small flag file beside it
(``imaging/flags.py``, ``Field.prepare_flags``); the canonical exposure is only
read.

* ``flags.fused_dq`` — masks and step flags as the combine sees them.
* ``Field.prepare_flags`` — the gate into the combine: freshness, incremental
  reuse, the NOT_ALIGNED quarantine. The canonical stays frozen.
* manifests — a changed flag file makes a mosaic stale.
"""

import os

import numpy as np
from astropy.io import fits

from campfire_pipeline.imaging import flags
from campfire_pipeline.nircam.field import Field
from campfire_pipeline.imaging.manifest import file_unchanged, input_entry
from campfire_pipeline.imaging.status import StepStatus

_DO_NOT_USE = 1
_ROOT = 'jw01727028001_04101_00003_nrcalong'


def _write_canonical(path, *, sci=None, cfmask=None, cfspike=None, spkfuse=True,
                     stamps=('CFP_JHAT', 'CFP_MASK')):
    """Write a minimal canonical exposure (primary + SCI + DQ [+ masks])."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    if sci is None:
        sci = np.arange(16, dtype=np.float32).reshape(4, 4)
    dq = np.zeros((4, 4), dtype=np.uint32)
    prim = fits.PrimaryHDU()
    for k in stamps:
        prim.header[k] = '2026-07-03T00:00:00'
    hdus = [prim, fits.ImageHDU(sci, name='SCI'), fits.ImageHDU(dq, name='DQ')]
    if cfmask is not None:
        hdus.append(fits.ImageHDU(cfmask.astype(np.uint8), name='CFMASK'))
    if cfspike is not None:
        ext = fits.ImageHDU(cfspike.astype(np.uint8), name='CFSPIKE')
        ext.header['SPKFUSE'] = spkfuse
        hdus.append(ext)
    fits.HDUList(hdus).writeto(path, overwrite=True)


def _make_field(tmp_path):
    f = Field(name='cosmos', filters=['f444w'], files=['jw01727*'],
              tangent_point=(150.0, 2.0), tiles={})
    f.setup_workspace(campfire_root=str(tmp_path))
    return f


def _bytes(path):
    with open(path, 'rb') as fh:
        return fh.read()


def test_masks_are_fused_on_read_and_the_canonical_is_never_written(tmp_path):
    f = _make_field(tmp_path)
    cf = np.zeros((4, 4), np.uint8)
    cf[0, 0] = 1
    canon = os.path.join(f.filter_dir('f444w'), f'{_ROOT}.fits')
    _write_canonical(canon, cfmask=cf)
    before = _bytes(canon)

    admitted = f.prepare_flags('f444w')

    assert admitted == [canon]                       # canonical paths, not copies
    work_dir = f.filter_dir('f444w', work=True)
    flag_file = flags.flag_path(work_dir, canon)
    assert 'nircam_work' in flag_file and os.path.exists(flag_file)
    assert os.path.getsize(flag_file) < os.path.getsize(canon) + 5760
    dq = flags.fused_dq(canon, fits.getdata(canon, 'DQ'), work_dir)
    assert dq[0, 0] & _DO_NOT_USE and dq.sum() == _DO_NOT_USE
    assert _bytes(canon) == before                   # the canonical stays frozen
    # without a flags dir the file is taken as it is
    assert not flags.fused_dq(canon, fits.getdata(canon, 'DQ'), None).any()


def test_spike_mask_is_fused_only_when_asked_and_written_to_be_applied(tmp_path):
    f = _make_field(tmp_path)
    spike = np.zeros((4, 4), np.uint8)
    spike[1, 2] = 1
    canon = os.path.join(f.filter_dir('f444w'), f'{_ROOT}.fits')
    work_dir = f.filter_dir('f444w', work=True)
    dq0 = np.zeros((4, 4), np.uint32)

    _write_canonical(canon, cfspike=spike, spkfuse=True)
    f.prepare_flags('f444w')                          # step not enabled this run
    assert not flags.fused_dq(canon, dq0, work_dir).any()
    f.prepare_flags('f444w', fuse_spike=True)
    dq = flags.fused_dq(canon, dq0, work_dir)
    assert dq[1, 2] == 1 and dq.sum() == 1
    assert flags.read_header(work_dir, canon)['SPKFUSED'] is True

    _write_canonical(canon, cfspike=spike, spkfuse=False)   # report-only extension
    f.prepare_flags('f444w', fuse_spike=True)
    assert not flags.fused_dq(canon, dq0, work_dir).any()


def test_step_flags_are_kept_until_the_canonical_changes(tmp_path):
    f = _make_field(tmp_path)
    canon = os.path.join(f.filter_dir('f444w'), f'{_ROOT}.fits')
    _write_canonical(canon)
    work_dir = f.filter_dir('f444w', work=True)
    f.prepare_flags('f444w')

    out = np.zeros((4, 4), np.uint32)
    out[2, 2] = 16 | 1
    flags.write_plane(work_dir, canon, 'OUT', out, '2026-07-03T01:00:00')
    assert flags.has_step(work_dir, canon, 'CFP_OUT')
    assert flags.fused_dq(canon, np.zeros((4, 4), np.uint32), work_dir)[2, 2] == 17

    # Canonical unchanged -> flag file kept -> CFP_OUT survives (combine skips),
    # and the status cache reads it from the flag file.
    status = StepStatus.scan([canon])
    f.prepare_flags('f444w', status=status)
    assert flags.has_step(work_dir, canon, 'CFP_OUT')
    assert status.has(canon, 'CFP_OUT') and not status.has(canon, 'CFP_BPIX')
    assert f.get_exposure_files('f444w', work=True, with_step='CFP_OUT') == [canon]

    # The spike setting changed -> reset.
    f.prepare_flags('f444w', fuse_spike=True)
    assert not flags.has_step(work_dir, canon, 'CFP_OUT')
    flags.write_plane(work_dir, canon, 'OUT', out, 'x')

    # Canonical rewritten with the same content (made again after a purge):
    # the flags and their FLAGID are kept, so no mosaic input goes stale.
    entry = input_entry(canon, flags_dir=work_dir)
    _write_canonical(canon)
    st = os.stat(canon)
    os.utime(canon, ns=(st.st_atime_ns, st.st_mtime_ns + 10_000_000_000))
    f.prepare_flags('f444w', fuse_spike=True)
    assert flags.has_step(work_dir, canon, 'CFP_OUT')
    assert file_unchanged(canon, entry, flags_dir=work_dir)
    f.prepare_flags('f444w', fuse_spike=True)       # now on the fast path
    assert file_unchanged(canon, entry, flags_dir=work_dir)

    # Canonical rewritten with new content (re-processed, re-aligned, mask
    # changed) -> reset, so the combine derives the flags again.
    for change in (dict(sci=np.ones((4, 4), np.float32)),
                   dict(cfmask=np.eye(4))):
        flags.write_plane(work_dir, canon, 'OUT', out, 'x')
        _write_canonical(canon, **change)
        f.prepare_flags('f444w', fuse_spike=True)
        assert not flags.has_step(work_dir, canon, 'CFP_OUT')
        assert flags.read_plane(work_dir, canon, 'OUT') is None
    assert f.get_exposure_files('f444w', work=True, with_step='CFP_OUT') == []
    _write_canonical(canon, cfmask=np.eye(4))
    with fits.open(canon, mode='update') as hdul:
        hdul['SCI'].header['CRVAL1'] = 150.001          # re-aligned
    flags.write_plane(work_dir, canon, 'OUT', out, 'x')
    f.prepare_flags('f444w', fuse_spike=True)
    assert flags.has_step(work_dir, canon, 'CFP_OUT') is False


def test_bad_pixel_flags_reset_the_outlier_flags(tmp_path):
    f = _make_field(tmp_path)
    canon = os.path.join(f.filter_dir('f444w'), f'{_ROOT}.fits')
    _write_canonical(canon)
    work_dir = f.filter_dir('f444w', work=True)
    f.prepare_flags('f444w')
    bits = np.ones((4, 4), np.uint32)
    flags.write_plane(work_dir, canon, 'OUT', bits * 16, 'x')
    flags.write_plane(work_dir, canon, 'BPIX', bits, 'threshold=0.80',
                      drop=('OUT',))
    assert flags.steps(work_dir, canon) == {'CFP_BPIX': 'threshold=0.80'}
    # a view without the outlier flags, as outlier detection takes its input
    dq = flags.fused_dq(canon, np.zeros((4, 4), np.uint32), work_dir,
                        planes=('BPIX',))
    assert (dq == 1).all()
    assert flags.clear_step(work_dir, canon, 'BPIX')
    assert not flags.clear_step(work_dir, canon, 'BPIX')
    assert flags.steps(work_dir, canon) == {}


def test_a_changed_flag_file_makes_a_mosaic_input_stale(tmp_path):
    f = _make_field(tmp_path)
    canon = os.path.join(f.filter_dir('f444w'), f'{_ROOT}.fits')
    _write_canonical(canon)
    work_dir = f.filter_dir('f444w', work=True)
    f.prepare_flags('f444w')
    entry = input_entry(canon, flags_dir=work_dir)
    assert entry['flags_id'] and file_unchanged(canon, entry, flags_dir=work_dir)
    flags.write_plane(work_dir, canon, 'OUT', np.zeros((4, 4), np.uint32), 'x')
    assert not file_unchanged(canon, entry, flags_dir=work_dir)
    # the exposure file itself has not changed
    assert file_unchanged(canon, entry)


def test_wcs_map_is_carried_and_a_changed_map_resets_the_flags(tmp_path):
    f = _make_field(tmp_path)
    canon = os.path.join(f.filter_dir('f444w'), f'{_ROOT}.fits')
    _write_canonical(canon)
    work_dir = f.filter_dir('f444w', work=True)
    m = dict(ra0=3.5, dec0=-30.4, rac=3.51, decc=-30.39, dx=1.5, dy=-2.25,
             xx=0.1, xy=-0.2, yx=0.3, yy=-0.4)
    name = os.path.basename(canon)
    f.prepare_flags('f444w', wcs_maps={name: m})
    assert flags.read_map(work_dir, canon) == m
    flags.write_plane(work_dir, canon, 'OUT', np.zeros((4, 4), np.uint32), 'x')
    f.prepare_flags('f444w', wcs_maps={name: m})          # same map: kept
    assert flags.has_step(work_dir, canon, 'CFP_OUT')
    f.prepare_flags('f444w', wcs_maps={name: dict(m, dx=1.6)})
    assert not flags.has_step(work_dir, canon, 'CFP_OUT')
    assert flags.read_map(work_dir, canon)['dx'] == 1.6
    f.prepare_flags('f444w')                               # no map any more
    assert flags.read_map(work_dir, canon) is None


def _stamp_algn(path, value):
    with fits.open(path, mode='update') as hdul:
        hdul[0].header['CFP_ALGN'] = value
        hdul.flush()


def test_prepare_flags_quarantines_not_aligned(tmp_path):
    # An align-enabled combine only admits exposures with a completed alignment.
    # BOTH failure modes are dropped (they'd drizzle with a raw WCS): a
    # CFP_ALGN=NOT_ALIGNED reject, and an exposure with no CFP_ALGN stamp at all
    # (align never solved it). Only the dof=... solution survives.
    f = _make_field(tmp_path)
    d = f.filter_dir('f444w')
    solved = os.path.join(d, f'{_ROOT}.fits')
    rejected = os.path.join(d, 'jw01727028001_04101_00004_nrcalong.fits')
    unstamped = os.path.join(d, 'jw01727028001_04101_00005_nrcalong.fits')
    _write_canonical(solved, stamps=())
    _write_canonical(rejected, stamps=())
    _write_canonical(unstamped, stamps=())            # no CFP_ALGN written
    _stamp_algn(solved, 'dof=shared res=0.01 n=30')
    _stamp_algn(rejected, 'NOT_ALIGNED')

    # Default: no quarantine -> all three exposures admitted.
    assert len(f.prepare_flags('f444w', overwrite=True)) == 3
    assert len(f.get_exposure_files('f444w', work=True)) == 3

    # With the quarantine, only the solved exposure survives; the flag files of
    # the rejected and unstamped ones are removed, so the steps, which
    # enumerate the exposures that have one, cannot see them.
    kept = f.prepare_flags('f444w', overwrite=True, exclude_not_aligned=True)
    assert kept == [solved]
    assert f.get_exposure_files('f444w', work=True) == [solved]
    work_dir = f.filter_dir('f444w', work=True)
    assert not os.path.exists(flags.flag_path(work_dir, rejected))
    assert not os.path.exists(flags.flag_path(work_dir, unstamped))
    assert os.path.exists(flags.flag_path(work_dir, solved))


def test_bad_pixel_step_clears_the_cached_outlier_stamp(tmp_path, monkeypatch):
    """Bad-pixel flags written after an earlier combine drop the outlier flags;
    the status cache must follow, or the outlier step is skipped and the mosaic
    is drizzled without them."""
    from campfire_pipeline.nircam import orchestrate
    from campfire_pipeline.nircam.steps import bad_pixel

    f = _make_field(tmp_path)
    canon = os.path.join(f.filter_dir('f444w'), f'{_ROOT}.fits')
    _write_canonical(canon)
    work_dir = f.filter_dir('f444w', work=True)
    f.prepare_flags('f444w')
    flags.write_plane(work_dir, canon, 'OUT', np.zeros((4, 4), np.uint32), 'x')
    status = StepStatus.scan([canon])
    f.prepare_flags('f444w', status=status)
    assert status.has(canon, 'CFP_OUT')

    def fake_dispatch(worker, items, **kw):
        for path in items:
            flags.write_plane(work_dir, path, 'BPIX', np.ones((4, 4), np.uint32),
                              'threshold=0.80', drop=('OUT',))

    monkeypatch.setattr(bad_pixel, 'build_bad_pixel_masks', lambda *a, **k: None)
    monkeypatch.setattr(orchestrate, 'dispatch', fake_dispatch)
    config = {'nircam': {'bad_pixel': {'enabled': True}}}
    orchestrate._run_bad_pixel(f, config, 'f444w', 1, False, status)
    assert status.has(canon, 'CFP_BPIX') and not status.has(canon, 'CFP_OUT')


def test_a_changed_noise_model_resets_the_flags(tmp_path):
    f = _make_field(tmp_path)
    canon = os.path.join(f.filter_dir('f444w'), f'{_ROOT}.fits')
    _write_canonical(canon)
    with fits.open(canon, mode='update') as hdul:
        hdul.append(fits.ImageHDU(np.ones((4, 4), np.float32), name='VAR_RNOISE'))
    work_dir = f.filter_dir('f444w', work=True)
    f.prepare_flags('f444w')
    flags.write_plane(work_dir, canon, 'OUT', np.zeros((4, 4), np.uint32), 'x')
    with fits.open(canon, mode='update') as hdul:      # variance rescaled only
        hdul['VAR_RNOISE'].data = hdul['VAR_RNOISE'].data * 1.7
    f.prepare_flags('f444w')
    assert not flags.has_step(work_dir, canon, 'CFP_OUT')
