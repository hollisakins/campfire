"""
Canonical NIRSpec spectrum-exposure file primitives (issue #212).

One canonical ``MultiSlitModel`` FITS per ``(exposure, detector, source)``,
mutated in place across stage2->3 and named by the bare product rootname (no
``_cal``/``_s2d`` suffix), mirroring the NIRCam canonical-exposure model
(``common/io.atomic_save``). It replaces the old four-file quartet
(``_cal`` / ``_cal_bkgsub`` / ``_s2d`` / ``_s2d_bkgsub``).

The live per-slit ``SCI``/``ERR``/``DQ``/``VAR_*`` arrays hold the *current*
reduction state — the calibrated frame after stage2a, the background-subtracted
frame after stage2b. Two classes of extra, non-schema HDU ride along:

* ``PRE_BKGSUB_{SCI,ERR,DQ,VAR_RNOISE,VAR_POISSON}`` — the pre-subtraction
  (cal-state) slit arrays, so stage2b's in-place leapfrog subtraction is
  reversible via :func:`restore_pre_bkgsub`. We stash the *full arrays* (not a
  single additive background a la the ``_rate`` ``CFBKG`` trick) because stage2b
  inverts/reapplies pathloss and pads/unpads to a common nod region, so the
  revert state is not a simple additive offset (design §3 PR-3).
* ``S2D_{SCI,DQ,VAR_RNOISE}`` / ``S2D_BKGSUB_{...}`` — the rectified (resampled)
  visualization views, cached for ``plots.py`` (was
  the standalone ``_s2d`` / ``_s2d_bkgsub`` files).

**Hard constraint** (same as the NIRCam canonical model, and as the ``_rate``
bkgsub precedent in ``masks.py``): ``DataModel.save()`` snapshots asdf refs to
whatever extensions exist at save time and drops non-schema HDUs. So every
custom HDU is written via a post-save astropy pass and read back the same way.
The PR-3 pre-implementation gate proved ``Spec3Pipeline`` reads the live slit
SCI and ignores these HDUs (byte-identical ``_spec``/``_x1d``/``_s2d``).
"""

import os

import numpy as np
from astropy.io import fits

# Per-slit data extensions carried into the revert (PRE_BKGSUB_*) HDUs, in
# FITS-extension order. (VAR_FLAT is intentionally omitted: stage2b's bkgsub
# does not modify it, so it never needs reverting.)
SLIT_ARRAY_EXTS = ('SCI', 'ERR', 'DQ', 'VAR_RNOISE', 'VAR_POISSON')

PRE_BKGSUB_PREFIX = 'PRE_BKGSUB'
S2D_PREFIX = 'S2D'
S2D_BKGSUB_PREFIX = 'S2D_BKGSUB'

# Canonical-file *format* version. Bumped only when the on-disk layout changes
# (an HDU is added/removed/renamed, or the primary-header contract shifts) — NOT
# when the science changes. Deliberately a standalone primary-header keyword
# (``CFSCHEMA``), *not* a ``CFP_*`` provenance card: it identifies the file
# format, so it must survive ``cfpipe nirspec reset`` (which clears the CFP_*
# state chain) and a stage2b re-save. A future format migrator reads it to find
# old-layout files. Absent ⇒ treated as version 1 (the format that shipped with
# issue #212): adding the keyword is itself not a layout change, so "missing" and
# "=1" denote the same physical format. The keyword only discriminates once it
# increments — every v2 file carries ``CFSCHEMA = 2`` and everything else is v1.
SCHEMA_VERSION_KEYWORD = 'CFSCHEMA'
SCHEMA_VERSION_COMMENT = 'campfire: canonical file format version'
# 2: stage 3 writes its outlier flags into DQ bit 4, the other sources' predicted light (``CONTAM``)
# and the bar offset (``BAROFFS``) into the file (``write_stage3``)
# 3: and the master background it subtracted from the frame, with its variance (``CONTAM`` planes
# ``MBKG`` / ``MBKGVAR``), so a fit to the frames needs no rate file or ``_mbkg.fits``
CANONICAL_SCHEMA_VERSION = 3

# EXTNAME prefixes for the non-schema HDUs this module manages. These are the
# HDUs that must be preserved across a ``DataModel.save()`` (which drops them).
CUSTOM_HDU_PREFIXES = (PRE_BKGSUB_PREFIX, S2D_PREFIX)


def is_custom_hdu(hdu):
    """True if ``hdu`` is one of the canonical file's managed non-schema HDUs."""
    name = (hdu.name or '').upper()
    return any(name.startswith(p) for p in CUSTOM_HDU_PREFIXES)


def schema_version_card(version=CANONICAL_SCHEMA_VERSION):
    """The ``(value, comment)`` tuple for the ``CFSCHEMA`` format keyword.

    Stamped at canonical-file birth (``stage2._finalize_canonical``). Returned as
    a dict so it composes with the other ``header_updates`` passed to the canonical
    writers (``save_canonical`` / ``append_extras``).
    """
    return {SCHEMA_VERSION_KEYWORD: (int(version), SCHEMA_VERSION_COMMENT)}


# The pipeline-computed exposure-group id (``observation.group_files``): one int
# per sub-pixel-dither group, spanning both detectors and all nods within it. It
# is NOT derivable from a single filename (it depends on the whole exposure set's
# dither pattern), so the pipeline stamps it here for deploy to populate the web
# nods-renderer grid with the exact pipeline grouping (NIRSpec review loop, §4.2).
# A standalone primary-header card (like ``CFSCHEMA``, NOT a ``CFP_*`` state card),
# so it survives ``cfpipe nirspec reset`` and stage2b's MultiSlitModel re-save.
EXP_GROUP_KEYWORD = 'CFEXPGRP'
EXP_GROUP_COMMENT = 'campfire: exposure group id (subpixel-dither)'


def exp_group_card(exp_group):
    """The ``(value, comment)`` dict for the ``CFEXPGRP`` card.

    Returned as a dict so it composes with the other ``header_updates`` passed to
    the canonical writers (``save_canonical`` / ``append_extras``).
    """
    return {EXP_GROUP_KEYWORD: (int(exp_group), EXP_GROUP_COMMENT)}


def read_exp_group(path_or_header):
    """Return a canonical file's stamped ``exp_group`` (int), or None if absent."""
    if isinstance(path_or_header, fits.Header):
        header = path_or_header
    else:
        header = fits.getheader(path_or_header)
    val = header.get(EXP_GROUP_KEYWORD)
    return int(val) if val is not None else None


def read_schema_version(path_or_header):
    """Return a canonical file's format version (int).

    Accepts a path or an already-open ``fits.Header``. A file with no
    ``CFSCHEMA`` keyword predates the keyword but is byte-format-identical to a
    ``CFSCHEMA = 1`` file, so it reads back as :data:`CANONICAL_SCHEMA_VERSION`'s
    baseline ``1`` (see the module constant for the rationale).
    """
    if isinstance(path_or_header, fits.Header):
        header = path_or_header
    else:
        header = fits.getheader(path_or_header)
    return int(header.get(SCHEMA_VERSION_KEYWORD, 1))


def open_multislit(path):
    """``jwst.datamodels.MultiSlitModel(path)`` of a canonical for reading, without asdf's validation
    of the WCS tree against its schemas: a quarter of the time of an open (0.75 s to 0.55 s), on a
    file jwst validated when it wrote it. What is read is the same."""
    import asdf
    from jwst.datamodels import MultiSlitModel
    with asdf.config_context() as cfg:
        cfg.validate_on_read = False
        return MultiSlitModel(path)


_SHARED = {}                  # this process's last canonicals, open (``shared_multislit``)
SHARED_KEPT = 32


def shared_multislit(path):
    """``open_multislit(path)`` kept open for this process's next readers: the last ``SHARED_KEPT``
    files, by modification time. A product reads each of its canonicals several times (its
    exposures, then each one's master background on the cutout) and an open is half a second.
    For reading only: the caller neither changes nor closes it."""
    key = (os.path.abspath(path), os.path.getmtime(path))
    m = _SHARED.pop(key, None)
    if m is None:
        m = open_multislit(path)
    _SHARED[key] = m                                   # the most recent last
    while len(_SHARED) > SHARED_KEPT:
        _SHARED.pop(next(iter(_SHARED))).close()
    return m


_SLIT_WCS = {}                # this process's last canonicals' slit geometry (``slit_wcs``)
SLIT_WCS_KEPT = 64


def slit_wcs(path, model=None):
    """What places a canonical's slit on the detector: (its detector -> slit_frame transform,
    grating, filter, xstart, ystart, cutout shape). Kept in this process for the last
    ``SLIT_WCS_KEPT`` files, by modification time: an open is half a second, and the joint first
    pass needs this of every exposure it has just loaded (``profile_extend._wcs_on``).
    ``model``: the file's ``open_multislit``, when the caller has it open."""
    key = (os.path.abspath(path), os.path.getmtime(path))
    if key not in _SLIT_WCS:
        m = model if model is not None else open_multislit(path)
        try:
            s = m.slits[0]
            got = (s.meta.wcs.get_transform('detector', 'slit_frame'), m.meta.instrument.grating,
                   m.meta.instrument.filter, int(s.xstart), int(s.ystart),
                   (int(s.data.shape[0]), int(s.data.shape[1])))
        finally:
            if model is None:
                m.close()
        while len(_SLIT_WCS) >= SLIT_WCS_KEPT:
            _SLIT_WCS.pop(next(iter(_SLIT_WCS)))
        _SLIT_WCS[key] = got
    return _SLIT_WCS[key]


def _tmp_path(path):
    """Sibling ``<base>.tmp<ext>`` (NOT ``<path>.tmp``): jwst DataModel.save()
    dispatches on the extension and rejects ``.tmp``. Matches common/io."""
    base, ext = os.path.splitext(path)
    return f'{base}.tmp{ext}' if ext else f'{path}.tmp'


def _remove_matching(hdulist, name, ver):
    """Delete every HDU in ``hdulist`` matching (EXTNAME, EXTVER) — replace step."""
    name = (name or '').upper()
    idx = [i for i, h in enumerate(hdulist)
           if (h.name or '').upper() == name and int(getattr(h, 'ver', 1) or 1) == int(ver)]
    for i in reversed(idx):
        del hdulist[i]


def read_slit_arrays(path, slit_extver=1, exts=SLIT_ARRAY_EXTS, prefix=None):
    """Return ``{ext: ndarray copy}`` for one slit's data extensions.

    Used to capture the pre-bkgsub (cal-state) arrays before stage2b overwrites
    the live slit. Missing extensions are skipped. With ``prefix`` the
    ``{prefix}_{ext}`` copies are read instead (e.g. ``PRE_BKGSUB_PREFIX``).
    """
    out = {}
    with fits.open(path, memmap=False) as hdul:
        for ext in exts:
            try:
                out[ext] = np.array(hdul[(f'{prefix}_{ext}' if prefix else ext, slit_extver)].data)
            except KeyError:
                pass
    return out


def make_prefixed_hdus(arrays, prefix, slit_extver=1):
    """Build ``ImageHDU``s named ``{prefix}_{ext}`` from an ``{ext: array}`` dict.

    Empty / None arrays are skipped — jwst's ResampleSpecStep leaves the slit
    DQ unallocated (shape ``(0,)``), and writing it as a real extension would
    desync it from the data array; absence matches the old ``DataModel.save()``
    behaviour (no extension for an empty array) so consumers fall back cleanly.
    """
    hdus = []
    for ext, data in arrays.items():
        if data is None:
            continue
        arr = np.asarray(data)
        if arr.size == 0:
            continue
        hdu = fits.ImageHDU(arr, name=f'{prefix}_{ext}')
        hdu.ver = int(slit_extver)
        hdus.append(hdu)
    return hdus


BKG_NODS_CARDS = ('BKGNODS', 'BKGOVR', 'BKGAUTO', 'BKGWHY')


def bkg_nods_cards(nods, overridden, auto=False, why=''):
    """Header cards recording which nods stage 2b subtracted as background
    (``BKG_NODS_CARDS``, all removed when the subtraction is reverted).

    ``BKGNODS`` is the comma-separated nod (exposure) numbers, or ``excluded`` when
    an empty override dropped this nod; ``BKGOVR`` says whether a
    nodded-background override chose them, ``BKGAUTO`` whether that override was
    chosen automatically (a cataloged neighbor of the slitlet), ``BKGWHY`` why
    (``manual``, or the cataloged neighbors and their light over the
    background); on a nod with no override it holds
    only a flag (``every background exposure: ...``: a bright neighbor from each).
    Stage 3 copies them into the ``EXPOSURES`` table, so the background choice is
    recorded in every product."""
    value = ','.join(str(int(n)) for n in nods) if nods else 'excluded'
    return {'BKGNODS': (value, 'nods subtracted as background (stage 2b)'),
            'BKGOVR': (bool(overridden), 'background nods set by an override'),
            'BKGAUTO': (bool(auto and overridden), 'override chosen automatically'),
            'BKGWHY': (str(why)[:68] if (overridden or why) else '', 'why the override, or a flag')}


def save_canonical(model, path, extra_hdus=None, header_updates=None,
                   preserve_existing_custom=True):
    """Save a jwst ``MultiSlitModel`` as the canonical file, re-attaching the
    non-schema custom HDUs that ``DataModel.save()`` drops.

    Mirrors ``common/io.atomic_save`` but for the MultiSlit canonical:

      1. (optional) snapshot the existing file's custom-prefix HDUs
         (``PRE_BKGSUB_*`` / ``S2D_*``) so a re-save doesn't lose them;
      2. ``model.save(tmp)`` — writes schema HDUs only;
      3. reopen ``tmp`` with astropy, (re)append the preserved + new
         ``extra_hdus`` (replace-or-append by EXTNAME/EXTVER), apply primary
         ``header_updates``;
      4. ``os.replace(tmp, path)`` — atomic.

    ``extra_hdus`` win over preserved HDUs of the same name.
    """
    tmp = _tmp_path(path)

    preserved = []
    if preserve_existing_custom and os.path.exists(path):
        with fits.open(path, memmap=False) as old:
            preserved = [h.copy() for h in old if is_custom_hdu(h)]

    model.save(tmp)

    extra_hdus = list(extra_hdus or [])
    # Drop any preserved HDU that an incoming extra replaces (match by name+ver).
    incoming_keys = {((h.name or '').upper(), int(getattr(h, 'ver', 1) or 1))
                     for h in extra_hdus}
    preserved = [h for h in preserved
                 if ((h.name or '').upper(), int(getattr(h, 'ver', 1) or 1)) not in incoming_keys]

    with fits.open(tmp, mode='update', memmap=False) as hdul:
        for hdu in preserved + extra_hdus:
            _remove_matching(hdul, hdu.name, getattr(hdu, 'ver', 1) or 1)
            hdul.append(hdu)
        if header_updates:
            for k, v in header_updates.items():
                hdul[0].header[k] = v
        hdul.flush()
    os.replace(tmp, path)


def append_extras(path, extra_hdus=None, header_updates=None):
    """Attach custom HDUs and/or primary header cards to an existing canonical
    file in place, without re-saving the datamodel (atomic via sibling tmp).

    Used by the resample step (append ``S2D_*`` views) and the exclusion paths
    (stamp ``CFP_BKG`` only). Replace-or-append by EXTNAME/EXTVER.
    """
    tmp = _tmp_path(path)
    with fits.open(path, memmap=False) as hdul:
        out = fits.HDUList([h.copy() for h in hdul])
        for hdu in (extra_hdus or []):
            _remove_matching(out, hdu.name, getattr(hdu, 'ver', 1) or 1)
            out.append(hdu)
        if header_updates:
            for k, v in header_updates.items():
                out[0].header[k] = v
        out.writeto(tmp, overwrite=True)
    os.replace(tmp, path)


def has_pre_bkgsub(path):
    """True if the canonical file carries revert (``PRE_BKGSUB_*``) arrays."""
    with fits.open(path, memmap=False) as hdul:
        return any((h.name or '').upper().startswith(PRE_BKGSUB_PREFIX) for h in hdul)


def restore_pre_bkgsub(path, slit_extver=1):
    """Reverse stage2b's in-place subtraction on the canonical file.

    Copies each ``PRE_BKGSUB_{ext}`` array back into the live slit ``{ext}``
    extension, drops the ``PRE_BKGSUB_*`` and now-stale ``S2D_BKGSUB_*`` HDUs,
    and clears the ``CFP_BKG`` / ``CFP_S2D`` state cards — returning the file to
    its calibrated (pre-bkgsub) state. Atomic via sibling tmp.

    Raises
    ------
    RuntimeError
        If no ``PRE_BKGSUB_*`` arrays are present (file was never bkgsub'd in
        place, or predates the canonical cutover).
    """
    if not has_pre_bkgsub(path):
        raise RuntimeError(
            f"{path}: no PRE_BKGSUB_* revert arrays; cannot restore "
            f"(re-run stage2 from the calibrated frame)")
    tmp = _tmp_path(path)
    with fits.open(path, memmap=False) as hdul:
        out = fits.HDUList([h.copy() for h in hdul])
        for arr_ext in SLIT_ARRAY_EXTS:
            pre_name = f'{PRE_BKGSUB_PREFIX}_{arr_ext}'
            if pre_name in out:
                out[(arr_ext, slit_extver)].data = np.array(out[pre_name].data)
        # Drop the revert arrays and the stale bkgsub s2d view.
        for i in reversed(range(len(out))):
            name = (out[i].name or '').upper()
            if name.startswith(PRE_BKGSUB_PREFIX) or name.startswith(S2D_BKGSUB_PREFIX):
                del out[i]
        for card in ('CFP_BKG', 'CFP_S2D') + BKG_NODS_CARDS:
            if card in out[0].header:
                del out[0].header[card]
        _drop_stage3(out, slit_extver)            # its flags and prediction were for the subtraction undone
        out.writeto(tmp, overwrite=True)
    os.replace(tmp, path)


# ---------------------------------------------------------------------------
# What stage 3 leaves in the file (``write_stage3``): everything the forward model needs besides
# the file's own arrays and the exposure's ``_mbkg.fits`` (``forward.load``)
# ---------------------------------------------------------------------------
OUTLIER_BIT = 16           # jwst DQ OUTLIER (bit 4). Nothing before stage 3 sets it in a canonical, so
                           # DQ & ~OUTLIER_BIT is the DQ stage 2 wrote
CONTAM_EXTNAME = 'CONTAM'
STAGE3_CARDS = {
    'CFOUTL': 'stage 3 outliers in DQ bit 4 (16)',
    'BAROFFS': 'bar offset added to slit y [slit units]',
}
# the planes of CONTAM, in order; the single-frame pair only when the master-background fit ran
CONTAM_PLANES = (
    ('NOD', 'other sources predicted light in the nod difference, as SCI'),
    ('NODMASK', 'nod difference: pixels left out where this > CONTKAPP x noise'),
    ('FRAME', 'the same in the frame minus master background, as SCI'),
    ('FRAMEMSK', 'frame: pixels left out where this > CONTKAPP x noise'),
    ('MBKG', 'master background subtracted from the frame, as SCI'),
    ('MBKGVAR', 'its variance, SCI units squared'),
)
# planes whose NaNs mean something (no master background there) and are kept; the others store 0
CONTAM_NAN_PLANES = ('MBKG', 'MBKGVAR')


# Stage 3 writes into a canonical after it has read it (``write_stage3``, ``clear_stage3``), so the
# file's time no longer says when the arrays stage 2 made last changed, and everything cached from
# those arrays (the joint first pass) would read as stale after every finished run. Stage 3's two
# writers therefore record the time of the content they found and set the file's time to the time
# they record; ``content_time`` returns the former while the latter still matches, i.e. while
# nothing else has written the file since.
CONTENT_TIME_CARDS = {
    'CFS3WRT': 'campfire: stage 3 wrote this file (unix s)',
    'CFCONTT': 'campfire: last write before stage 3 (unix s)',
}
CONTENT_TIME_TOLERANCE = 1e-3
_CONTENT_TIME = {}          # path -> (file time, content time)


def content_time(path):
    """When the arrays stage 2 wrote into ``path`` last changed: the file's time, or the time
    stage 3 found it at when stage 3 was the last to write it (bit 4 of the DQ arrays, ``CONTAM``
    and its cards, which nothing before stage 3 reads). Any other file: its time."""
    mtime = os.path.getmtime(path)
    hit = _CONTENT_TIME.get(path)
    if hit is not None and hit[0] == mtime:
        return hit[1]
    out = mtime
    try:
        h = fits.getheader(path)
        wrote, before = h.get('CFS3WRT'), h.get('CFCONTT')
        if wrote is not None and before is not None and abs(float(wrote) - mtime) < CONTENT_TIME_TOLERANCE:
            out = float(before)
    except (OSError, ValueError, TypeError):
        pass
    _CONTENT_TIME[path] = (mtime, out)
    return out


def _replace_as_stage3(hdul, tmp, path):
    """Write ``hdul`` over ``path`` as a stage-3 write: the content time carried in its cards and
    the file's time set to the recorded write time (``content_time``)."""
    import time
    before = content_time(path)
    now = round(time.time(), 3)
    hdul[0].header['CFS3WRT'] = (now, CONTENT_TIME_CARDS['CFS3WRT'])
    hdul[0].header['CFCONTT'] = (round(before, 3), CONTENT_TIME_CARDS['CFCONTT'])
    hdul.writeto(tmp, overwrite=True)
    os.utime(tmp, (now, now))
    os.replace(tmp, path)
    _CONTENT_TIME.pop(path, None)


def _drop_stage3(hdul, slit_extver=1):
    """In an open HDUList: bit 4 cleared in the live and pre-subtraction DQ, ``CONTAM`` and the
    stage-3 cards removed. Returns True when anything changed."""
    changed = False
    for name in ('DQ', f'{PRE_BKGSUB_PREFIX}_DQ'):
        try:
            h = hdul[(name, slit_extver)]
        except KeyError:
            continue
        if h.data is not None and np.any(np.asarray(h.data) & OUTLIER_BIT):
            h.data = (np.asarray(h.data) & ~np.uint32(OUTLIER_BIT)).astype(h.data.dtype)
            changed = True
    for i in reversed(range(len(hdul))):
        if (hdul[i].name or '').upper() == CONTAM_EXTNAME:
            del hdul[i]
            changed = True
    for card in STAGE3_CARDS:
        if card in hdul[0].header:
            del hdul[0].header[card]
            changed = True
    return changed


def has_stage3(path):
    """True when stage 3 left its flags, prediction or cards in the file."""
    with fits.open(path, memmap=False) as hdul:
        return (any(c in hdul[0].header for c in STAGE3_CARDS)
                or any((h.name or '').upper() == CONTAM_EXTNAME for h in hdul))


def clear_stage3(path, slit_extver=1):
    """Remove what stage 3 wrote (``write_stage3``) before Spec3 runs again: a flag left in the DQ
    would enter its crf and read as found again. Rewrites the file only when there is something to
    remove. Returns True when it did."""
    if not has_stage3(path):
        return False
    tmp = _tmp_path(path)
    with fits.open(path, memmap=False) as hdul:
        out = fits.HDUList([h.copy() for h in hdul])
        _drop_stage3(out, slit_extver)
        _replace_as_stage3(out, tmp, path)
    return True


def write_stage3(path, nod_outliers=None, frame_outliers=None, contam=None, bar_offset=None, slit_extver=1):
    """Stage 3's inputs to the fit, into the canonical (in place, atomic): what the forward model
    needs besides the file's arrays and the exposure's ``_mbkg.fits`` (``forward.load``).

    nod_outliers : boolean mask on the cutout of the pixels Spec3's outlier detection flagged in this
        exposure (the nod differences' fit): DQ bit 4 of the live DQ.
    frame_outliers : the same for the frame minus master background (its own outlier detection and
        hot pixels, ``mbkg_extraction.outlier_flags``): bit 4 of ``PRE_BKGSUB_DQ``.
    contam : dict(planes={plane name: array on the cutout} of ``CONTAM_PLANES``, kappa=..., state=...)
        or None: one losslessly compressed ``CONTAM`` image (planes x cutout). Besides the predicted
        light it holds the master background the frames were made with (``MBKG``, ``MBKGVAR``).
    bar_offset : the bar offset added to the slit positions [slit units], ``BAROFFS``.

    Bit 4 is replaced, not added to: the file then carries exactly this run's flags."""
    tmp = _tmp_path(path)
    with fits.open(path, memmap=False) as hdul:
        out = fits.HDUList([h.copy() for h in hdul])
        _drop_stage3(out, slit_extver)
        for name, mask in (('DQ', nod_outliers), (f'{PRE_BKGSUB_PREFIX}_DQ', frame_outliers)):
            if mask is None:
                continue
            h = out[(name, slit_extver)]
            mask = np.asarray(mask, bool)
            if mask.shape != h.data.shape:
                raise ValueError(f'{os.path.basename(path)}: {name} is {h.data.shape}, flags {mask.shape}')
            h.data = (np.asarray(h.data) | np.where(mask, OUTLIER_BIT, 0)).astype(h.data.dtype)
        out[0].header['CFOUTL'] = (nod_outliers is not None or frame_outliers is not None, STAGE3_CARDS['CFOUTL'])
        for key, (val, comment) in schema_version_card().items():   # a canonical born before v2 now holds v2
            out[0].header[key] = (val, comment)
        if bar_offset is not None:
            out[0].header['BAROFFS'] = (float(bar_offset), STAGE3_CARDS['BAROFFS'])
        if contam is not None and contam.get('planes'):
            out.append(_contam_hdu(contam, out[('SCI', slit_extver)].data.shape))
        _replace_as_stage3(out, tmp, path)


def _contam_hdu(contam, shape):
    names = [n for n, _ in CONTAM_PLANES if n in contam['planes']]
    unknown = set(contam['planes']) - {n for n, _ in CONTAM_PLANES}
    if unknown:
        raise ValueError(f'CONTAM: unknown planes {sorted(unknown)}')
    cube = np.stack([np.asarray(contam['planes'][n], np.float32) if n in CONTAM_NAN_PLANES
                     else np.nan_to_num(np.asarray(contam['planes'][n], np.float32)) for n in names])
    if cube.shape[1:] != tuple(shape):
        raise ValueError(f'CONTAM: planes {cube.shape[1:]} are not on the cutout {tuple(shape)}')
    h = fits.CompImageHDU(cube, name=CONTAM_EXTNAME, compression_type='GZIP_2', quantize_level=0.0)
    for i, n in enumerate(names, 1):
        h.header[f'PLANE{i}'] = (n, dict(CONTAM_PLANES)[n][:47])
    h.header['BUNIT'] = ('MJy', 'as SCI')
    if contam.get('kappa') is not None:
        h.header['CONTKAPP'] = (float(contam['kappa']), 'mask threshold, in the pixel noise')
    if contam.get('state'):
        h.header['CONTSTAT'] = (str(contam['state'])[:68], 'how the nod-difference fit used it')
    return h


def read_contam(path):
    """``CONTAM`` of a canonical as dict(planes={name: array}, kappa, state), or None."""
    with fits.open(path, memmap=False) as hdul:
        if CONTAM_EXTNAME not in hdul:
            return None
        h = hdul[CONTAM_EXTNAME]
        cube = np.asarray(h.data, float)
        names = [h.header[f'PLANE{i}'] for i in range(1, cube.shape[0] + 1)]
        return dict(planes=dict(zip(names, cube)), kappa=h.header.get('CONTKAPP'), state=h.header.get('CONTSTAT', ''))


def master_background_planes(path):
    """The master background stage 3 subtracted from a canonical's frame and its variance, on its
    cutout in SCI's units: (sky, variance) from ``CONTAM``, or None when the file has none (written
    before ``CFSCHEMA`` 3, or stage 3 made no master-background spectrum)."""
    c = read_contam(path)
    if c is None or 'MBKG' not in c['planes'] or 'MBKGVAR' not in c['planes']:
        return None
    return c['planes']['MBKG'], c['planes']['MBKGVAR']
