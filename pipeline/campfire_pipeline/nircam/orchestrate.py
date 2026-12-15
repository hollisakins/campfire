"""
Orchestrators for the canonical-exposure NIRCam pipeline.

Two phase-level entry points (``run_process``, ``run_combine``) and one
single-step dispatcher (``run_step``). Both phases iterate over the
field's filters; within a filter, the per-exposure steps run via
``common.parallel.dispatch`` (with ``n_processes`` workers), the
per-filter ensemble steps (persistence, build_bad_pixel_masks) run
serially, and the per-visit ensemble step (outlier) dispatches one
visit per worker via the same ``dispatch`` helper.

The legacy ``stage1.py`` / ``stage2.py`` / ``stage3.py`` orchestrators
remain in place for now but are not invoked from the new CLI.
"""

import functools
import glob
import os
import warnings
import hashlib
import json

import numpy as np
from importlib import import_module

from astropy.io import fits

from campfire_pipeline.common import cfp
from campfire_pipeline.common.io import log
from campfire_pipeline.common.parallel import dispatch as _dispatch
from campfire_pipeline.config import (
    align_enabled, get_nircam_step_config, hashed_steps, step_config_hashes,
)

from campfire_pipeline.imaging.status import StepStatus

# Step worker functions are imported lazily (see ``_load_step`` and the
# per-runner local imports below), NOT at module top. Each step module pulls
# in heavy scientific deps — photutils.segmentation via wisp/striping
# (~140s to import on cluster NFS), matplotlib via outlier, the jwst/crds
# stack via detector1/image2. Importing ``orchestrate`` is what every
# ``cfpipe`` invocation does (the NIRCam CLI imports it at module top), so an
# eager step import made *every* command — including ``--help`` and a
# ``combine`` run that never touches the process-phase steps — pay for all of
# them. Deferring the import to the moment a phase actually dispatches a step
# keeps startup proportional to the work being done.


# Step ordering — also used by the CLI to validate ``cfpipe nircam <step>``
# names. Each entry is (step_name, cfp_key_or_None). ``cfp_key`` is None for
# resample (mosaic outputs are stamped with CMPFRVER, not CFP_*).
PROCESS_STEPS = [
    ('detector1',   'CFP_DET1'),
    # jackknife must sit between detector1 (creates the _jump.fits sidecar)
    # and persistence (deletes it) — the GROUPDQ patterns it needs exist
    # only in that window.
    ('jackknife',   'CFP_JACK'),
    ('persistence', 'CFP_PERS'),
    ('wisp',        'CFP_WISP'),
    ('image2',      'CFP_IMG2'),
    ('edge',        'CFP_EDGE'),
    # bkg replaces the former striping (CFP_1F) + sky (CFP_SKY) + variance
    # (CFP_VAR) steps; edge now runs before it so edge DQ feeds the mask.
    ('bkg',         'CFP_BKG'),
    ('diag_striping', 'CFP_DIAG'),
    ('wcs_shift',   'CFP_SHFT'),
    ('preview',     'CFP_PREV'),
]

COMBINE_STEPS = [
    ('apply_mask', 'CFP_MASK'),
    ('spike_mask', 'CFP_SPKE'),
    ('bad_pixel',  'CFP_BPIX'),
    ('outlier',    'CFP_OUT'),
    ('resample',   None),
]

ALL_STEPS = PROCESS_STEPS + COMBINE_STEPS
# 'align' is not a PROCESS_STEP: it is a phase of its own after process
# (run_align). It is a valid target for `run_step` / the `align` CLI command,
# so it joins the known step names.
STEP_NAMES = [name for name, _ in ALL_STEPS] + ['align']
# Ordered (step, cfp_key) list with `align` at its place between process and
# combine, for the CLI `status` columns and `reset --from <step>` key lookup.
CFP_STEPS = PROCESS_STEPS + [('align', 'CFP_ALGN')] + COMBINE_STEPS

# Combine steps that read the canonical exposures through their combine flag
# files (apply_mask is excluded — it writes the canonical's CFMASK). Running
# any of these standalone via ``run_step`` must bring the flag files up to date
# first (Field.prepare_flags).
_COMBINE_WORK_STEPS = {'bad_pixel', 'outlier', 'resample'}


def _require_campfire_engine(cfg, step):
    """The ``jwst`` (Image3Pipeline) outlier and resample engines are retired:
    they worked on full copies of the exposures. A config that still asks for
    one is an error, not a silent switch."""
    implementation = cfg.get('implementation', 'campfire')
    if implementation != 'campfire':
        raise ValueError(
            f"[nircam.{step}].implementation = {implementation!r} is no longer "
            f"supported: the jwst engine was retired. Remove the key (or set "
            f"it to 'campfire').")

# Steps that hit CRDS — used by run_step() to decide when to pre-fetch
# reference files before parallel dispatch. striping now runs *after* image2
# (on flat-fielded, flux-calibrated cal-stage data) so it no longer resolves a
# flat itself; wisp still runs in the rate frame and resolves its own flat.
_CRDS_STEPS = {'detector1', 'jackknife', 'wisp', 'image2'}


def dispatch(func, tasks, **kwargs):
    """``common.parallel.dispatch`` that carries the active config hashes into
    every worker process, so the step cards a worker stamps are paired with
    their ``CFH_*`` hash (see ``common/cfp.py``)."""
    return _dispatch(func, tasks, initializer=cfp.set_config_hashes,
                     initargs=(cfp.config_hashes(),), **kwargs)



def _cli_name(field):
    """The ``cfpipe <instrument>`` command group that reduces *field*."""
    return getattr(field, 'instrument', 'nircam')


class ConfigMismatchError(RuntimeError):
    """Combine was asked to use exposures whose config hashes do not match the
    current config (or that carry none) without the matching override."""


def _activate_config_hashes(config, field):
    """Register the current config's hashes for stamping; return the expected
    ``{CFP key: hash or None}`` (None = the config switches the step off)."""
    expected = step_config_hashes(config, field)
    cfp.set_config_hashes(expected)
    return expected


def _config_state(status, path, expected, keys, table=None):
    """Compare one exposure's config hashes with the current config.

    Returns ``(mismatched, unhashed)``, two lists of CFP keys among *keys*:
    steps recorded on *path* whose hash differs from *expected* (including a
    step the config now switches off), and steps recorded with no hash at all
    (processed before config hashes existed). A step not recorded on *path* is
    neither when it has simply not run yet. It is a mismatch when the config
    switches it on (*table*'s switchable keys) and the exposure went past it: a
    later step is recorded, so it was processed with the step off, and running
    the step now would be out of order. That test is limited to the steps a
    config can switch (a step that always runs can leave no card on a failure
    it means to retry) and to exposures that carry hashes (older ones are
    *unhashed* as a whole).
    """
    mismatched, unhashed = [], []
    order = status.keys
    switchable = (table or hashed_steps(None)).switchable_keys
    hashed = any(status.has(path, k) and status.hash(path, k) is not None for k in keys)
    for key in keys:
        if not status.has(path, key):
            if (hashed and key in switchable and expected.get(key)
                    and any(status.has(path, later)
                            for later in order[order.index(key) + 1:])):
                mismatched.append(key)
            continue
        got = status.hash(path, key)
        if got is None:
            unhashed.append(key)
        elif got != expected.get(key):
            mismatched.append(key)
    return mismatched, unhashed


def _uncal_roots(field, filt, tiles=None):
    """Root names of the exposures of *filt* whose uncal file is on disk."""
    return {os.path.basename(u).removesuffix('_uncal.fits')
            for u in field.get_uncal_files(filt, tiles=tiles)}


def _reprocess_mismatched(field, filters, status, expected, tiles=None,
                          source_roots=_uncal_roots, source='uncal files'):
    """Queue exposures whose process-step config hashes no longer match.

    A mismatched exposure is forgotten in the status cache, so the first
    process step regenerates its canonical from its source file and every
    later step runs again under the current config. Nothing on disk is
    touched here, and an exposure whose source is not on disk is left as it
    is (later steps must not run a second time on already-processed pixels).
    Exposures without any hashes predate them and are left alone.

    *source_roots* ``(field, filt, tiles=)`` gives the root names of the
    canonical exposures that can be regenerated (by default those with an
    uncal file); *source* names those files in the log.
    """
    table = hashed_steps(field)
    keys = list(table.process.values())
    n_reprocess = n_unhashed = n_no_uncal = 0
    for filt in filters:
        try:
            exposures = field.get_exposure_files(filt, tiles=tiles)
        except RuntimeError:
            continue
        roots = None
        for path in exposures:
            mismatched, unhashed = _config_state(status, path, expected,
                                                 keys, table)
            if not mismatched:
                n_unhashed += bool(unhashed)
                continue
            if roots is None:
                roots = source_roots(field, filt, tiles=tiles)
            if os.path.basename(path).removesuffix('.fits') in roots:
                status.forget(path)
                n_reprocess += 1
            else:
                n_no_uncal += 1
    if n_reprocess:
        log(f"process: {n_reprocess} exposure(s) were processed under a "
            f"different config; reprocessing them from their {source}")
    if n_no_uncal:
        log(f"process: WARNING — {n_no_uncal} exposure(s) were processed under "
            f"a different config but their {source} are not on disk; left "
            f"as they are (combine will refuse them)")
    if n_unhashed:
        log(f"process: {n_unhashed} exposure(s) carry no config hashes "
            f"(processed before they existed); left as they are "
            f"(--overwrite reprocesses them)")
    return n_reprocess


def _held_exposures(field, exposures, status, overwrite=False):
    """The members of *exposures* an ensemble process step must leave as they
    are: processed under another config, and not queued for reprocessing by
    :func:`_reprocess_mismatched` (outside the run's tiles, or their source
    file is not on disk).

    An ensemble step works on a whole batch and rewrites every member, with
    the current config's hash beside its stamp. Doing that to such an
    exposure would redo one step on pixels the later steps already changed,
    and erase the mismatch combine refuses it for. They stay in the batch as
    context and are not written. Nothing is held under ``overwrite`` (every
    step runs again from the first) or with no config hashes registered.
    """
    expected = cfp.config_hashes()
    if overwrite or not expected:
        return []
    table = hashed_steps(field)
    keys = list(table.process.values())
    return [p for p in exposures
            if _config_state(status, p, expected, keys, table)[0]]


def _check_combine_config(field, filters, status, expected, tiles=None,
                          epoch=None, allow_unhashed=False,
                          allow_mismatch=False, exclude_not_aligned=False):
    """Refuse a combine whose inputs do not reflect the current config.

    The mosaic manifest records one resolved config; that is only true when
    every input exposure was processed under it. Raises
    :class:`ConfigMismatchError` unless the matching override is set.

    With *exclude_not_aligned* (an align-enabled field, without
    ``--include-unaligned``), exposures with no completed alignment are left
    out: :meth:`Field.prepare_flags` keeps them out of the mosaic, so they
    are not its inputs.

    Inputs calibrated under more than one CRDS context or ``jwst`` version are
    reported, never refused: whether the difference matters for NIRCam imaging
    is the reducer's call (see :func:`_warn_mixed_calibration`).
    """
    table = hashed_steps(field)
    keys = list(table.process.values())
    mismatched, unhashed = {}, {}
    calibration = {'CRDS_CTX': {}, 'CAL_VER': {}}
    for filt in filters:
        for path in field.get_exposure_files(filt, tiles=tiles, epoch=epoch):
            try:
                hdr = fits.getheader(path, 0)
            except OSError:
                hdr = None
            if exclude_not_aligned and hdr is not None and \
                    not field.has_alignment(path, hdr):
                continue
            for card, seen in calibration.items():
                value = hdr.get(card) if hdr is not None else None
                if value:
                    seen[str(value)] = seen.get(str(value), 0) + 1
            bad, none = _config_state(status, path, expected, keys, table)
            if bad:
                mismatched.setdefault(filt, []).append(path)
            elif none:
                unhashed.setdefault(filt, []).append(path)

    def _summary(by_filter):
        return ', '.join(f'{f}: {len(v)}' for f, v in sorted(by_filter.items()))

    _warn_mixed_calibration(calibration)
    problems = []
    if mismatched:
        msg = (f"{sum(map(len, mismatched.values()))} exposure(s) were "
               f"processed under a different config ({_summary(mismatched)})")
        if allow_mismatch:
            log(f"combine: WARNING — {msg}; combining anyway "
                f"(--allow-config-mismatch)")
        else:
            problems.append(
                f"{msg}. Run `cfpipe {_cli_name(field)} process --field "
                f"{field.name}` to "
                f"reprocess them, or pass --allow-config-mismatch.")
    if unhashed:
        msg = (f"{sum(map(len, unhashed.values()))} exposure(s) carry no "
               f"config hashes ({_summary(unhashed)})")
        if allow_unhashed:
            log(f"combine: {msg}; combining anyway (--allow-unhashed)")
        else:
            problems.append(
                f"{msg}: they were processed before config hashes existed, so "
                f"the config they were processed under is unknown. Pass "
                f"--allow-unhashed to combine them, or reprocess with "
                f"`cfpipe {_cli_name(field)} process --overwrite`.")
    if problems:
        raise ConfigMismatchError("combine: " + " ".join(problems))


def _warn_mixed_calibration(calibration):
    """Log a warning when combine inputs carry more than one CRDS context or
    ``jwst`` version. *calibration* maps a header card (``CRDS_CTX``,
    ``CAL_VER``) to ``{value: exposure count}``.

    A warning only. Neither value is part of the config hashes: most CRDS
    context bumps do not touch the NIRCam imaging references, and a ``jwst``
    patch release rarely changes pixels, so refusing (or reprocessing) on every
    difference would cost far more than it protects. The manifest records both
    per input, so the mix stays visible in the mosaic's record.
    """
    labels = {'CRDS_CTX': 'CRDS context', 'CAL_VER': 'jwst version'}
    for card, seen in calibration.items():
        if len(seen) > 1:
            mix = ', '.join(f'{v} ({n})' for v, n in sorted(seen.items()))
            log(f"combine: WARNING — inputs were calibrated under more than "
                f"one {labels[card]}: {mix}. Combining them as they are.")


def _flag_config_state(field, filtname, expected, tiles=None, epoch=None):
    """Compare the combine flag files of a filter with the current config.

    Returns ``(mismatched, unhashed)``, two sets of exposure basenames: flag
    files with a bad_pixel / outlier stamp made under another config (or made
    with bad_pixel off and now it is on), and ones whose stamp carries no hash
    at all (made before config hashes existed, or by a step driven directly),
    so the config they were made under is unknown. (The flag files record each
    step's config hash beside its stamp, see ``nircam/flags.py``.)

    Limited to the run's *tiles* / *epoch* subset, which is all the ensemble
    steps will rerun on. A flag file outside it keeps its stamps and its old
    hashes: resetting it here would drop its outlier stamp with nothing to put
    it back, and the next resample of its own tile would leave the exposure
    out. It is reset by the combine that covers it.
    """
    from campfire_pipeline.nircam import flags as _flags
    # the combine steps that stamp the flag file (spike_mask stamps the canonical)
    keys = [k for k in hashed_steps(field).combine.values()
            if k in _flags.FLAG_KEYS]
    flags_dir = field.filter_dir(filtname, work=True)
    mismatched, unhashed = set(), set()
    for path in field.get_exposure_files(filtname, work=True, tiles=tiles,
                                         epoch=epoch):
        hdr = _flags.read_header(flags_dir, path)
        if hdr is None:
            continue
        hashes = cfp.get_hashes(hdr)
        # ... or made with bad_pixel off and now it is on: the exposure went
        # past the step (outlier ran), so its flags are derived again.
        skipped_bpix = (expected.get('CFP_BPIX') and 'CFP_BPIX' not in hdr
                        and 'CFP_OUT' in hdr)
        name = os.path.basename(path)
        if skipped_bpix or any(k in hashes and hashes[k] != expected.get(k)
                               for k in keys):
            mismatched.add(name)
        elif any(k in hdr and k not in hashes for k in keys):
            unhashed.add(name)
    return mismatched, unhashed


def _stale_flags(field, filtname, expected, announce=True, tiles=None,
                 epoch=None):
    """Basenames of exposures whose combine flag files do not reflect the
    current bad_pixel / outlier config, so :meth:`Field.prepare_flags` resets
    them and the ensemble steps run again under it: the ones made under
    another config, and the ones whose stamps carry no hash (the config they
    were made under is unknown, and the mosaic manifest must not record the
    current one for them). See :func:`_flag_config_state`.
    """
    mismatched, unhashed = _flag_config_state(field, filtname, expected,
                                              tiles=tiles, epoch=epoch)
    if mismatched and announce:
        log(f"combine: the bad_pixel / outlier flags of {len(mismatched)} "
            f"exposure(s) of {filtname} were made under a different config; "
            f"deriving them again")
    if unhashed and announce:
        log(f"combine: the bad_pixel / outlier flags of {len(unhashed)} "
            f"exposure(s) of {filtname} carry no config hash (made before "
            f"they existed); deriving them again")
    return mismatched | unhashed


def _check_resample_inputs(field, config, filtname, expected, status,
                           tiles=None, epoch=None, allow_unhashed=False,
                           allow_mismatch=False):
    """Refuse a standalone resample whose inputs the combine steps before it
    left under another config.

    The full combine phase runs apply_mask, spike_mask, bad_pixel and outlier
    first, each redoing what the current config changed. A standalone
    resample runs none of them, yet writes a mosaic manifest recording the
    current config, so it checks what they left instead:

    * the bad_pixel / outlier flags (:func:`_flag_config_state`);
    * the spike mask on the canonical exposure, when the config applies one:
      its ``CFP_SPKE`` hash, or its absence;
    * the spike-mask setting each flag file was made with (``SPKFUSED``):
      the flags would be reset if it were brought to the current one.

    A different config needs ``allow_mismatch``; a stamp with no config hash
    (made before they existed) needs ``allow_unhashed``. Under an override the
    inputs are resampled as they are: nothing is reset.
    """
    from campfire_pipeline.nircam import flags as _flags
    mismatched, unhashed = _flag_config_state(field, filtname, expected,
                                              tiles=tiles, epoch=epoch)
    reasons_bad, reasons_none = [], []
    if mismatched:
        reasons_bad.append(
            f"the bad_pixel / outlier flags of {len(mismatched)} exposure(s) "
            f"were made under a different config")
    if unhashed:
        reasons_none.append(
            f"the bad_pixel / outlier flags of {len(unhashed)} exposure(s) "
            f"carry no config hash")

    fuse = _spike_fuse(field, config)
    want = expected.get('CFP_SPKE')
    spike_keys = [k for k in hashed_steps(field).combine.values()
                  if k not in _flags.FLAG_KEYS]
    flags_dir = field.filter_dir(filtname, work=True)
    n_setting = n_spike_bad = n_spike_none = 0
    for path in field.get_exposure_files(filtname, work=True, tiles=tiles,
                                         epoch=epoch):
        hdr = _flags.read_header(flags_dir, path)
        if hdr is not None and bool(hdr.get('SPKFUSED', False)) != fuse:
            n_setting += 1
        if not (fuse and want and 'CFP_SPKE' in spike_keys):
            continue
        if not status.has(path, 'CFP_SPKE'):
            n_spike_bad += 1          # the mask the config asks for was never made
        elif status.hash(path, 'CFP_SPKE') is None:
            n_spike_none += 1
        elif status.hash(path, 'CFP_SPKE') != want:
            n_spike_bad += 1
    if n_setting:
        reasons_bad.append(
            f"the flags of {n_setting} exposure(s) were made with the spike "
            f"mask {'off' if fuse else 'on'} and the config now has it "
            f"{'on' if fuse else 'off'}")
    if n_spike_bad:
        reasons_bad.append(
            f"the spike mask of {n_spike_bad} exposure(s) was made under a "
            f"different config, or not at all")
    if n_spike_none:
        reasons_none.append(
            f"the spike mask of {n_spike_none} exposure(s) carries no config "
            f"hash")

    problems = []
    for reasons, allowed, option, what in (
            (reasons_bad, allow_mismatch, '--allow-config-mismatch',
             'resampling them as they are'),
            (reasons_none, allow_unhashed, '--allow-unhashed',
             'resampling them as they are')):
        if not reasons:
            continue
        msg = f"{filtname}: " + '; '.join(reasons)
        if allowed:
            log(f"resample: WARNING — {msg}; {what} ({option})")
        else:
            problems.append(
                f"{msg}. Run `cfpipe {_cli_name(field)} combine --field "
                f"{field.name}` to redo those steps and resample, or pass "
                f"{option} to resample them as they are.")
    if problems:
        raise ConfigMismatchError("resample: " + " ".join(problems))


def _detector_sorted(paths):
    """Order exposure paths detector-major (stable within detector).

    Tasks are independent, so dispatch order is free to choose — but
    ``Pool.map`` hands each worker a contiguous chunk, so detector-major
    order makes a worker's chunk mostly single-detector. Per-worker
    reference caches (wisp templates, flats, bad-pixel masks — all keyed
    per detector) then hit instead of thrash.
    """
    def key(p):
        base = os.path.basename(p)
        parts = base.removesuffix('.fits').split('_')
        # Detector is the 4th underscore field in both canonical and uncal
        # names (jw..._<visitgrp>_<expnum>_<detector>[_uncal].fits) — same
        # token the step modules themselves parse.
        det = parts[3] if len(parts) > 3 else ''
        return (det, base)
    return sorted(paths, key=key)

# Per-exposure steps dispatched through the generic ``_run_per_exposure``
# helper: step_name -> (step module basename, worker callable, CFP key). The
# module is imported lazily inside the runner so ``orchestrate`` import never
# drags in a step the current phase won't run.
_PER_EXPOSURE_STEPS = {
    'jackknife':  ('jackknife',   'jackknife_step',   'CFP_JACK'),
    'wisp':       ('wisp',        'wisp_step',        'CFP_WISP'),
    'image2':     ('image2',      'image2_step',      'CFP_IMG2'),
    'edge':       ('edge',        'edge_step',        'CFP_EDGE'),
    'bkg':        ('bkg',         'bkg_step',         'CFP_BKG'),
    'preview':    ('preview',     'preview_step',     'CFP_PREV'),
    'apply_mask': ('apply_masks', 'apply_masks_step', 'CFP_MASK'),
}


def _load_step(module_basename, func_name):
    """Import and return a step's worker callable on demand.

    Kept tiny and explicit so the lazy-import intent is obvious at each call
    site — see the module docstring for why step modules are not imported at
    the top of ``orchestrate``.
    """
    module = import_module(f'campfire_pipeline.nircam.steps.{module_basename}')
    return getattr(module, func_name)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _group_by_visit(exposure_files):
    """Return ``{visit: [paths...]}`` keyed on the leading ``jw...`` token."""
    visits = {}
    for f in exposure_files:
        visit = os.path.basename(f).split('_')[0]
        visits.setdefault(visit, []).append(f)
    return visits


def _visit_membership_matches(manifest, visit, visit_files):
    """True iff an outlier *manifest* recorded exactly the current *visit_files*
    as this visit's own inputs.

    Catches a member dropped from the visit (a NOT_ALIGNED quarantine, a new
    skip/exclusion, a tile re-scope) that the per-file hash check alone would
    miss — the survivors' hashes still match the larger manifest, so outlier
    would be skipped and resample would reuse CR masks computed with the
    now-absent exposure still pooled. A manifest input belongs to this visit iff
    its filename's leading ``jw...`` token is the visit; cross-visit overlap
    inputs (a different token) are excluded here and validated by
    ``outlier_step``'s full input-set check on the slow path.
    """
    manifest_this_visit = {inp['filename'] for inp in manifest.get('inputs', [])
                           if inp['filename'].split('_')[0] == visit}
    return manifest_this_visit == {os.path.basename(f) for f in visit_files}


def _read_sregions(exposure_files):
    """Return S_REGION header strings parallel to ``exposure_files``."""
    sregions = []
    for f in exposure_files:
        with fits.open(f, memmap=False) as hdul:
            with warnings.catch_warnings():
                warnings.simplefilter('ignore')
                sregions.append(hdul[1].header['S_REGION'])
    return sregions


# ---------------------------------------------------------------------------
# Per-step runners (used by run_process / run_combine / run_step)
# ---------------------------------------------------------------------------

def _filter_pending(step_name, exposures, cfp_key, status, overwrite):
    """Drop exposures that already carry ``cfp_key`` per the cache.

    Returns ``(pending, skipped_count)``. Logs a single summary line if
    anything was filtered out.
    """
    if overwrite:
        return list(exposures), 0
    pending = [f for f in exposures if not status.has(f, cfp_key)]
    skipped = len(exposures) - len(pending)
    if skipped:
        log(f"{step_name}: {skipped}/{len(exposures)} already have "
            f"{cfp_key}; skipping those")
    return pending, skipped


def _filter_pending_masks(exposures, field, overwrite):
    """apply_mask's pending set: exposures whose CFMASK does not match the .reg.

    The mask's input is a file a reviewer can add, edit or remove after the
    first combine, so a ``CFP_MASK`` stamp alone does not mean done (#478).
    An exposure is pending when it has no stamp or its stamp was built from
    other ``.reg`` contents; each re-run for a changed mask is logged, so a
    mask drawn after the first combine is never skipped in silence.
    """
    if overwrite:
        return list(exposures)
    from campfire_pipeline.imaging.steps.apply_masks import (
        mask_staleness, reg_file_for)
    pending, changed = [], []
    for f in exposures:
        reason = mask_staleness(cfp.step_value(f, 'CFP_MASK'),
                                reg_file_for(f, field.mask_dir))
        if reason is None:
            continue
        pending.append(f)
        if reason != 'not yet run':
            changed.append((os.path.basename(f).removesuffix('.fits'), reason))
    skipped = len(exposures) - len(pending)
    if skipped:
        log(f"apply_mask: {skipped}/{len(exposures)} have CFP_MASK matching "
            f"their .reg input; skipping those")
    if changed:
        log(f"apply_mask: re-applying {len(changed)} exposure(s) whose mask "
            f"input changed since the last run:")
        for root, reason in changed:
            log(f"  {root}: {reason}")
    return pending


_GRISM_EXP_TYPES = ('NRC_WFSS', 'NRC_TSGRISM')


def _filter_imaging_uncals(uncals, step_name):
    """Drop NIRCam grism uncals before they enter the imaging pipeline.

    Image2Pipeline's photom step matches imaging on (filter, pupil), but the
    NIRCam phot_table has multiple rows per (filter, pupil) for WFSS — one
    per spectral order — so a grism exposure routed through the imaging
    branch raises ``MatchFitsTableRowError``. Defense in depth: the download
    filter is the primary gate; this catches anything that slips through.
    """
    keep = []
    skipped = 0
    for u in uncals:
        try:
            exp_type = fits.getval(u, 'EXP_TYPE', ext=0)
        except (OSError, KeyError):
            # Unreadable / missing keyword: keep, let the step fail loudly
            keep.append(u)
            continue
        if exp_type in _GRISM_EXP_TYPES:
            skipped += 1
        else:
            keep.append(u)
    if skipped:
        log(f"{step_name}: skipping {skipped} grism exposure(s) "
            f"(EXP_TYPE in {_GRISM_EXP_TYPES}); imaging pipeline only")
    return keep


def _run_detector1(field, config, filtname, n_processes, overwrite, status,
                   tiles=None):
    uncals = field.get_uncal_files(filtname, tiles=tiles)
    if not uncals:
        log(f"detector1: no uncal files for {filtname}")
        return

    uncals = _filter_imaging_uncals(uncals, 'detector1')
    if not uncals:
        log(f"detector1: no imaging uncals for {filtname} after grism filter")
        return

    if not overwrite:
        pending = []
        for u in uncals:
            rootname = os.path.basename(u).removesuffix('_uncal.fits')
            canonical = field.get_exposure_path(rootname, filtname)
            if os.path.exists(canonical) and status.has(canonical, 'CFP_DET1'):
                continue
            pending.append(u)
        skipped = len(uncals) - len(pending)
        if skipped:
            log(f"detector1: {skipped}/{len(uncals)} canonicals already have "
                f"CFP_DET1; skipping those")
    else:
        pending = list(uncals)

    if not pending:
        return

    from campfire_pipeline.nircam.steps.detector1 import detector1_step
    cfg = get_nircam_step_config('detector1', config, field)
    pending = _detector_sorted(pending)
    log(f"detector1: dispatching {len(pending)} files for {filtname}")
    dispatch(detector1_step, pending, n_processes=n_processes,
             field=field, step_config=cfg, overwrite=overwrite,
             status=status, reduction_version=_resolve_reduction_version(config))
    new_canonical = [
        field.get_exposure_path(
            os.path.basename(u).removesuffix('_uncal.fits'), filtname,
        )
        for u in pending
    ]
    status.add_paths(new_canonical)
    status.mark_all(
        [c for c in new_canonical if os.path.exists(c)], 'CFP_DET1',
    )


def _run_jackknife(field, config, filtname, n_processes, overwrite, status,
                   tiles=None):
    """Jackknife ramp-fit zero-point correction. On by default; a field or
    user config can disable it via ``[nircam.jackknife].enabled = false``."""
    cfg = get_nircam_step_config('jackknife', config, field)
    if not cfg.get('enabled', True):
        log(f"jackknife: disabled by config; skipping {filtname}")
        return
    _run_per_exposure('jackknife', field, config, filtname,
                      n_processes, overwrite, status, tiles=tiles)


def _run_persistence(field, config, filtname, n_processes, overwrite, status,
                     tiles=None):
    exposures = field.get_exposure_files(filtname, tiles=tiles)
    if not exposures:
        log(f"persistence: no exposures for {filtname}")
        return
    # Persistence is an ensemble step — it re-runs the whole batch unless every
    # member is already done. So we only short-circuit the "all done" case.
    if not overwrite and all(status.has(f, 'CFP_PERS') for f in exposures):
        log(f"persistence: CFP_PERS already set on all {len(exposures)} "
            f"exposures for {filtname}; skipping")
        return
    from campfire_pipeline.nircam.steps.persistence import persistence_step
    cfg = dict(get_nircam_step_config('persistence', config, field))
    # The jackknife step's only input is the _jump.fits sidecar this step
    # deletes. Tell persistence whether jackknife is enabled so it retains
    # sidecars for exposures the correction has not stamped yet (standalone
    # `cfpipe nircam persistence` invocations, interrupted runs).
    jk_cfg = get_nircam_step_config('jackknife', config, field)
    cfg['jackknife_enabled'] = bool(jk_cfg.get('enabled', True))
    # Exposures left under another config (see _held_exposures) stay in the
    # batch, since an earlier exposure's saturation flags the ones after it,
    # and are not rewritten.
    hold = _held_exposures(field, exposures, status, overwrite=overwrite)
    if hold:
        if all(status.has(f, 'CFP_PERS') for f in exposures if f not in hold):
            return
        log(f"persistence: {len(hold)} exposure(s) of {filtname} were "
            f"processed under a different config and are left as they are")
    written = persistence_step(exposures, field, cfg, overwrite=overwrite,
                               status=status, hold=hold)
    status.mark_all(written if hold else exposures, 'CFP_PERS')


def _run_per_exposure(step_name, field, config, filtname,
                      n_processes, overwrite, status, tiles=None, epoch=None):
    """Generic per-exposure parallel dispatch.

    Filters out already-stamped exposures *before* spinning up the worker
    pool — a no-op pass on a finished field skips the Pool entirely. The
    step's worker callable is imported lazily here (after the early-out
    checks), so a no-op pass doesn't import the step's heavy deps at all.

    ``epoch`` restricts to the named epoch's exposure subset (used by the
    combine-phase ``apply_mask`` step); process-phase steps pass ``None``.
    """
    module_basename, func_name, cfp_key = _PER_EXPOSURE_STEPS[step_name]
    if step_name == 'apply_mask' and getattr(field, 'MASKS_IN_FLAGS', False):
        return          # the field applies its masks in prepare_flags
    exposures = field.get_exposure_files(filtname, tiles=tiles, epoch=epoch)
    if not exposures:
        log(f"{step_name}: no exposures for {filtname}")
        return
    if step_name == 'apply_mask':
        pending = _filter_pending_masks(exposures, field, overwrite)
    else:
        pending, _ = _filter_pending(step_name, exposures, cfp_key, status,
                                     overwrite)
    if not pending:
        return
    fn = _load_step(module_basename, func_name)
    cfg = get_nircam_step_config(step_name, config, field)
    pending = _detector_sorted(pending)
    log(f"{step_name}: dispatching {len(pending)} exposures for {filtname}")
    dispatch(fn, pending, n_processes=n_processes,
             field=field, step_config=cfg, overwrite=overwrite,
             status=status)
    if step_name == 'apply_mask':
        # A changed or removed mask also clears CFP_SPKE on the canonical;
        # re-read the headers so spike_mask sees that in this same run.
        status.rescan(pending)
    else:
        status.mark_all(pending, cfp_key)


def _run_diag_striping(field, config, filtname, n_processes, overwrite, status,
                       tiles=None):
    """Opt-in scattered-light diagonal striping. Disabled unless a field
    sets ``[field.diag_striping].enabled = true``."""
    cfg = get_nircam_step_config('diag_striping', config, field)
    if not cfg.get('enabled', False):
        log(f"diag_striping: disabled by config; skipping {filtname}")
        return
    exposures = field.get_exposure_files(filtname, tiles=tiles)
    if not exposures:
        log(f"diag_striping: no exposures for {filtname}")
        return
    pending, _ = _filter_pending('diag_striping', exposures, 'CFP_DIAG',
                                 status, overwrite)
    if not pending:
        return
    from campfire_pipeline.nircam.steps.diag_striping import diag_striping_step
    log(f"diag_striping: dispatching {len(pending)} exposures for {filtname}")
    dispatch(diag_striping_step, pending, n_processes=n_processes,
             field=field, step_config=cfg, overwrite=overwrite,
             status=status)
    status.mark_all(pending, 'CFP_DIAG')


def _run_wcs_shift(field, config, filtname, n_processes, overwrite, status,
                   tiles=None):
    """Opt-in pre-JHAT astrometric shift. No-op unless ``[[<field>.wcs_shift]]``
    rules are defined in fields.toml."""
    rules = field.wcs_shift_rules
    if not rules:
        log(f"wcs_shift: no rules; skipping {filtname}")
        return
    exposures = field.get_exposure_files(filtname, tiles=tiles)
    if not exposures:
        log(f"wcs_shift: no exposures for {filtname}")
        return

    from campfire_pipeline.nircam.steps.wcs_shift import (
        wcs_shift_step, _match_rule,
    )
    # Pre-filter to exposures actually matched by some rule. Saves I/O on
    # the (typical) majority of files that no rule touches — they're never
    # stamped, so _filter_pending wouldn't catch them.
    matched = []
    for f in exposures:
        rootname = os.path.basename(f).removesuffix('.fits')
        if _match_rule(rootname, filtname, rules) is not None:
            matched.append(f)
    if not matched:
        log(f"wcs_shift: no exposures match any rule for {filtname}")
        return

    pending, _ = _filter_pending('wcs_shift', matched, 'CFP_SHFT', status,
                                 overwrite)
    if not pending:
        return
    cfg = dict(get_nircam_step_config('wcs_shift', config, field))
    cfg['rules'] = rules
    log(f"wcs_shift: dispatching {len(pending)} exposures for {filtname}")
    dispatch(wcs_shift_step, pending, n_processes=n_processes,
             field=field, step_config=cfg, overwrite=overwrite,
             status=status)
    # Rescan (not mark_all): the workers stamped CFP_SHFT but also SCRUBBED any
    # stale CFP_JHAT/CFP_ALGN (the WCS they described no longer exists), and
    # mark_all can only add keys — a same-run align skip check must see
    # the scrub, not the phase-start snapshot.
    status.rescan(pending)


def _spike_fuse(field, config):
    """True when the spike mask should be applied in the combine."""
    cfg = get_nircam_step_config('spike_mask', config, field)
    return bool(cfg.get('enabled', False)) and cfg.get('mode', 'mask') == 'mask'


def _run_spike_mask(field, config, filtname, n_processes, overwrite, status,
                    tiles=None, epoch=None):
    """Opt-in diffraction-spike mask (``[nircam.spike_mask].enabled``).

    An ensemble step: a spike pixel is masked only where exposures at another
    roll angle cover the same sky, so the whole filter is recomputed whenever
    any exposure lacks ``CFP_SPKE``. Writes the canonical's CFSPIKE extension.
    """
    cfg = get_nircam_step_config('spike_mask', config, field)
    if not cfg.get('enabled', False):
        log(f"spike_mask: disabled by config; skipping {filtname}")
        return
    exposures = field.get_exposure_files(filtname, tiles=tiles, epoch=epoch)
    if not exposures:
        log(f"spike_mask: no exposures for {filtname}")
        return
    pending, _ = _filter_pending('spike_mask', exposures, 'CFP_SPKE', status,
                                 overwrite)
    # A spike mask computed under a different config is recomputed too, and
    # one that carries no hash (made before they existed): the config it was
    # made under is unknown, and the manifest records the current one.
    want = cfp.config_hashes().get('CFP_SPKE')
    pending_set = set(pending)
    restale = [f for f in exposures if f not in pending_set
               and want is not None and status.hash(f, 'CFP_SPKE') != want]
    if restale:
        log(f"spike_mask: {len(restale)} exposure(s) for {filtname} carry a "
            f"mask from a different config (or with no config hash); "
            f"recomputing")
    if not pending and not restale:
        return
    from campfire_pipeline.nircam.steps.spike_mask import spike_mask_filter
    spike_mask_filter(filtname, exposures, field, cfg, overwrite=overwrite,
                      status=status)
    # every exposure was rewritten with a new stamp and hash
    status.rescan(exposures)
    status.mark_all(exposures, 'CFP_SPKE')


def _run_bad_pixel(field, config, filtname, n_processes, overwrite, status,
                   tiles=None, epoch=None):
    cfg = get_nircam_step_config('bad_pixel', config, field)
    # Opt-in step: only useful in the many-exposure regime where the empirical
    # DO_NOT_USE rate beats the CRDS prior. Disabled by default; enable per
    # field via [nircam.bad_pixel].enabled = true. Asked before the exposures
    # are listed: a Roman block's listing is thousands of file checks.
    if not cfg.get('enabled', False):
        log(f"bad_pixel: disabled by config; skipping {filtname}")
        return
    # Combine phase: the exposures admitted to the combine; the step writes
    # their flag files, never the frozen canonical.
    exposures = field.get_exposure_files(filtname, work=True, tiles=tiles,
                                         epoch=epoch)
    if not exposures:
        log(f"bad_pixel: no exposures for {filtname}")
        return
    from campfire_pipeline.nircam.steps.bad_pixel import (
        build_bad_pixel_masks, bad_pixel_step,
    )
    # Ensemble: build per-detector masks once (no CFP key — it's a reference
    # product, not a per-exposure mutation). Cheap to call when up-to-date,
    # but we still skip when --overwrite is off and all reference products
    # exist (handled inside build_bad_pixel_masks).
    build_bad_pixel_masks(filtname, exposures, field, cfg, overwrite=overwrite)
    # Per-exposure: record the mask in each exposure's flag file
    pending, _ = _filter_pending('bad_pixel', exposures, 'CFP_BPIX', status,
                                 overwrite)
    if not pending:
        return
    pending = _detector_sorted(pending)
    log(f"bad_pixel: dispatching {len(pending)} exposures for {filtname}")
    dispatch(bad_pixel_step, pending, n_processes=n_processes,
             field=field, step_config=cfg, overwrite=overwrite,
             status=status)
    # The workers record CFP_BPIX in the flag files and drop the outlier flags
    # made under the previous bad-pixel flags (CFP_OUT with them). Read the
    # stamps back, so the outlier step sees those exposures as not done.
    status.load_flags(pending, field.filter_dir(filtname, work=True))


def _run_outlier(field, config, filtname, n_processes, overwrite, status,
                 tiles=None, epoch=None):
    """Per-visit outlier detection (``steps/outlier.py``).

    Parallelization
    ---------------
    Visits are dispatched in parallel across ``n_processes`` workers. Each
    visit writes only the flag files of its own exposures (atomically) while
    reading other visits' exposures and flag files as cross-visit overlap
    padding. The canonical exposures are only read. Because outlier detection
    only ADDS flags, parallel runs cannot crash; the only observable
    difference vs. serial is that a worker may read an overlap exposure's
    flags before the visit owning it has recorded its new outlier flags,
    producing a small median bias in those overlap pixels. Intra-program
    scoping (the default) keeps overlap small. Set ``--processes 1`` for a
    strictly sequential, ordering-stable run.
    """
    cfg = get_nircam_step_config('outlier', config, field)
    _require_campfire_engine(cfg, 'outlier')
    from campfire_pipeline.imaging.steps.outlier import outlier_step_campfire

    exposures = field.get_exposure_files(filtname, work=True, tiles=tiles,
                                         epoch=epoch)
    if not exposures:
        log(f"outlier: no exposures for {filtname}")
        return
    if cfg.get('scope', 'visit') == 'block':
        # A region's grid, in blocks (steps/outlier.py): an exposure is
        # compared with every admitted exposure near it, not only those of
        # this run's tiles, and its flag file says what it was compared with.
        from campfire_pipeline.imaging.steps.outlier import (
            outlier_block_campfire)
        every = field.get_exposure_files(filtname, work=True)
        outlier_block_campfire(
            exposures, every, _read_sregions(every), field, cfg,
            processes=n_processes, overwrite=overwrite)
        status.load_flags(exposures, field.filter_dir(filtname, work=True))
        return
    visits = _group_by_visit(exposures)

    # Pre-filter visits whose members all carry CFP_OUT *AND* whose manifest
    # is unchanged (cheap check); the step itself runs for the rest. The
    # CFP_OUT-only short-circuit avoids the polygon-overlap setup work done at
    # the top of the step on no-op runs.
    from campfire_pipeline.nircam.manifest import (
        file_unchanged, load_manifest,
    )

    def _visit_up_to_date(visit, visit_files):
        if not all(status.has(f, 'CFP_OUT') for f in visit_files):
            return False
        manifest_path = os.path.join(
            field.filter_dir(filtname), f'outlier_{visit}_manifest.json',
        )
        manifest = load_manifest(manifest_path)
        if manifest is None:
            return False
        # A member dropped from this visit (e.g. a NOT_ALIGNED quarantine) must
        # force outlier to re-run, else resample reuses CR masks computed with
        # the now-absent exposure still pooled (see _visit_membership_matches).
        if not _visit_membership_matches(manifest, visit, visit_files):
            return False
        # Check that visit_files (a subset of all_inputs) still match their
        # recorded entries. file_unchanged compares the science AND astrometric
        # digests: a re-aligned exposure has identical SCI/DQ and a new WCS,
        # so a pixels-only comparison would reuse CR masks derived under the old
        # astrometry.
        old_by_name = {inp['filename']: inp for inp in manifest['inputs']}
        for f in visit_files:
            bn = os.path.basename(f)
            if bn not in old_by_name:
                return False
            if not file_unchanged(f, old_by_name[bn]):
                return False
        return True

    pending_visits = {}
    for visit, visit_files in visits.items():
        if not overwrite and _visit_up_to_date(visit, visit_files):
            continue
        pending_visits[visit] = visit_files
    skipped = len(visits) - len(pending_visits)
    if skipped:
        log(f"outlier: {skipped}/{len(visits)} visits already up-to-date "
            f"for {filtname}; skipping those")
    if not pending_visits:
        return

    sregions = _read_sregions(exposures)
    log(f"outlier: {len(pending_visits)} visits for {filtname}")

    scope = cfg.get('scope', 'visit')
    if scope == 'filter':
        # One pass per program over every pending visit; it runs its own
        # worker processes (steps/outlier.py:outlier_filter_campfire).
        from campfire_pipeline.imaging.steps.outlier import (
            outlier_filter_campfire)
        outlier_filter_campfire(pending_visits, exposures, sregions, field,
                                cfg, processes=n_processes,
                                overwrite=overwrite, status=status)
        for _, visit_files in pending_visits.items():
            status.mark_all(visit_files, 'CFP_OUT')
        return
    if scope != 'visit':
        raise ValueError(f"outlier: scope must be 'visit' or 'filter', not "
                         f"{scope!r}")

    tasks = [(visit, visit_files)
             for visit, visit_files in sorted(pending_visits.items())]
    dispatch(outlier_step_campfire, tasks, n_processes=n_processes,
             use_starmap=True,
             filter_files=exposures, sregions=sregions,
             field=field, step_config=cfg,
             overwrite=overwrite, status=status)
    # Each worker records CFP_OUT in the flag files; sync the parent's
    # in-memory cache so the resample step later in the combine phase sees
    # freshly-stamped exposures.
    for _, visit_files in pending_visits.items():
        status.mark_all(visit_files, 'CFP_OUT')


def _file_sha256(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def _publish_alignment_catalog(field, path):
    """Keep a copy of the reference catalog at *path* in the field's products
    tree, as ``astrom_cat_<sha12>_<filename>`` (layout kind
    ``<instrument>_align_catalog``; the tree is the instrument's own, so a
    MIRI field keeps its copy under ``products/miri/``), and return the copy's
    filename.

    The catalog itself lives in the reference tree, which is reducer state and
    is never deployed; the copy is what a deploy uploads and a release freezes,
    so a mosaic can always be traced to the catalog it was aligned to. The name
    carries the first 12 hex digits of the content hash: a catalog edited in
    place gets a new copy, and the one that mosaics built earlier still name
    is left as it was. Written only when missing, through a temporary file
    whose name is not a product's (a crash must not leave one to be deployed).
    """
    import shutil
    from campfire_layout import ALIGN_CATALOG_PREFIX
    sha = _file_sha256(path)
    copy_name = f"{ALIGN_CATALOG_PREFIX}{sha[:12]}_{os.path.basename(path)}"
    dest = os.path.join(field.products_dir, copy_name)
    if not (os.path.exists(dest) and os.path.getsize(dest) == os.path.getsize(path)
            and _file_sha256(dest) == sha):
        os.makedirs(field.products_dir, exist_ok=True)
        # one temporary file per writer: combine jobs of two filters of the
        # field can publish the same catalog at once
        tmp = os.path.join(field.products_dir,
                           f'.{copy_name}.{os.getpid()}.tmp')
        shutil.copyfile(path, tmp)
        os.replace(tmp, dest)
    return copy_name


def _catalog_entry(name, path, copy):
    return {'name': name, 'sha256': _file_sha256(path) if path else None,
            'copy': copy}


def _aligned_catalog_hashes(exposures):
    """The distinct refcat hashes (``rc=`` of ``CFP_ALGN``) on *exposures*."""
    found = set()
    for path in exposures or ():
        try:
            rc = _algn_refcat_hash(cfp.step_value(path, 'CFP_ALGN'))
        except OSError:
            continue
        if rc:
            found.add(rc)
    return found


def _borrowed_donor(exposures):
    """The filter *exposures* took their alignment from (``CFP_ALGN =
    'borrowed=<donor> m=<hash>'``, ``align/borrow.py``), or None when they were
    solved on their own sources. With more than one donor among them (not a
    configuration the borrow plan allows), the most common one."""
    from campfire_pipeline.nircam.align.borrow import BORROWED_PREFIX
    donors = {}
    for path in exposures or ():
        try:
            value = str(cfp.step_value(path, 'CFP_ALGN') or '')
        except OSError:
            continue
        if value.startswith(BORROWED_PREFIX):
            donor = value[len(BORROWED_PREFIX):].split()[0]
            donors[donor] = donors.get(donor, 0) + 1
    return max(sorted(donors), key=donors.get) if donors else None


def _alignment_record(field, config, filtname, exposures=None):
    """The reference catalog(s) *filtname*'s exposures were aligned to, for the
    mosaic manifest: ``{method, catalogs: [{name, sha256, copy, role?}]}``, or
    None when the field is not aligned or names no catalog. ``copy`` names
    the catalog's copy in the field's products tree (None when the catalog is
    not on disk).

    An align field has up to two catalogs (:func:`align_catalogs`), each
    recorded with its ``role``: the ``absolute`` one places the field on the
    sky, and the optional ``reference`` one, in the same frame, is what the
    exposures are solved against when the config names it. Together they
    define the astrometric frame, so both are recorded and copied.

    The catalog the exposures were solved against is the one *exposures* say
    (the ``rc=`` hash on their alignment card), which is not always the one
    configured now: the setting, or the file, can change without align having
    run again. Such a catalog is recorded from its copy in the products tree,
    or by its short hash alone (``rc``) when no copy is left. Exposures without
    the hash (older solutions) say nothing, and the configured catalogs are
    recorded for them.

    A filter that borrowed another filter's visit corrections
    (``[<field>.<instrument>.align.borrow]``) was solved against nothing of
    its own: its frame is the donor's. The record is then the donor's (its
    exposures' catalogs, and its own catalog where ``reference_by_filter``
    names one), with ``borrowed_from`` naming the donor.
    """
    def entry(name, role=None):
        path = os.path.join(field.refcat_dir, name)
        present = os.path.exists(path)
        rec = _catalog_entry(
            name, path if present else None,
            _publish_alignment_catalog(field, path) if present else None)
        if role:
            rec['role'] = role
        return rec

    align_cfg = get_nircam_step_config('align', config, field)
    aligned = align_enabled(config, field)
    donor = _borrowed_donor(exposures) if aligned else None
    if donor:
        try:
            exposures = field.get_exposure_files(donor)
        except RuntimeError:
            exposures = []
    if aligned:
        method = 'align'
        absolute = align_cfg.get('absolute') or align_cfg.get('refcat')
        reference = align_cfg.get('reference')
        if donor:
            # the donor's own catalog, where the field names one per filter
            by_filter = {str(k).lower(): v for k, v in
                         (align_cfg.get('reference_by_filter') or {}).items()}
            reference = by_filter.get(donor.lower(), reference)
        reference = reference if isinstance(reference, str) and reference else None
        if not absolute and not reference:
            return None
        configured = [entry(name, role) for name, role in
                      ((reference, 'reference'), (absolute, 'absolute')) if name]
    else:
        return None
    # the catalog align solves against: the reference one when named
    solved = configured[0]
    anchor = configured[1:]          # the absolute catalog behind a reference one
    used = _aligned_catalog_hashes(exposures) if method == 'align' else set()
    current = (solved['sha256'] or '')[:8]
    def record(catalogs):
        out = {'method': method, 'catalogs': catalogs}
        if donor:
            out['borrowed_from'] = donor
        return out

    if not used or used == {current}:
        return record(configured)

    from campfire_layout import ALIGN_CATALOG_PREFIX
    by_rc = {c['sha256'][:8]: c for c in configured if c['sha256']}
    catalogs = []
    for rc in sorted(used):
        if rc in by_rc:
            catalogs.append(by_rc[rc])
            continue
        copies = sorted(glob.glob(os.path.join(
            field.products_dir, f'{ALIGN_CATALOG_PREFIX}{rc}*')))
        if copies:
            copy = os.path.basename(copies[0])
            catalogs.append(_catalog_entry(
                copy[len(ALIGN_CATALOG_PREFIX) + 13:], copies[0], copy))
        else:
            catalogs.append({'name': None, 'sha256': None, 'copy': None,
                             'rc': rc})
    # the absolute catalog goes with the reference one built on it
    if solved in catalogs:
        catalogs += [c for c in anchor if c not in catalogs]
    log(f"resample: WARNING — {filtname} exposures were aligned to a catalog "
        f"other than the configured {solved['name']} "
        f"(rc={', '.join(sorted(used))}); the manifest records the one(s) "
        f"they were aligned to. Run `cfpipe {_cli_name(field)} align` to "
        f"re-solve them "
        f"against {solved['name']}.")
    return record(catalogs)


def _manifest_provenance(field, config, filtname, flags=None):
    """Run-level facts recorded on every mosaic manifest of *filtname*.

    ``alignment`` is a function of a mosaic's own inputs, not a value: tiles of
    one filter can hold exposures solved against different catalogs, and each
    manifest names only the ones its mosaic was built from."""
    from campfire_pipeline.config import resolve_imaging_config
    # a field that plans its tiles (a Roman region field) records, per tile,
    # the token its planner tells a current tile by
    plan_tokens = getattr(field, 'plan_tokens', None)
    return {
        'plan_token': plan_tokens(config, filtname) if plan_tokens else None,
        'config': resolve_imaging_config(config, field),
        'config_hashes': step_config_hashes(config, field),
        'alignment': functools.partial(_alignment_record, field, config,
                                       filtname),
        'excluded': {
            'reviewer': sorted(field.excluded_exposures.get(filtname, [])),
            'skip': sorted(field.skip),
        },
        'flags': dict(flags or {}),
    }


def _run_resample(field, config, filtname, n_processes, overwrite, status,
                  reduction_version, tiles=None, epoch=None, flags=None):
    # Read the outlier-finished exposures (with their flag files); the mosaic is
    # written to the canonical filter dir (resample_step derives it from
    # field.filter_dir).
    # ``tiles`` both coarse-filters the input here and tells resample_step which
    # tiles to drizzle (its own precise per-tile SCI-WCS selection narrows
    # further within this set). ``epoch`` subsets the drizzle inputs to the
    # named epoch and labels the mosaics with the epoch name.
    exposures = field.get_exposure_files(filtname, with_step='CFP_OUT',
                                         status=status, work=True, tiles=tiles,
                                         epoch=epoch)
    if not exposures:
        log(f"resample: no CFP_OUT-stamped exposures for {filtname}")
        return
    from campfire_pipeline.imaging.steps.resample import resample_step
    cfg = get_nircam_step_config('resample', config, field)
    _require_campfire_engine(cfg, 'resample')
    resample_step(filtname, exposures, field, cfg, reduction_version,
                  overwrite=overwrite, tiles=tiles, epoch=epoch,
                  n_threads=n_processes,
                  provenance=_manifest_provenance(field, config, filtname,
                                                  flags=flags))


# Dispatch table: step name → callable that takes (field, config, filtname,
# n_processes, overwrite, status). Resample needs reduction_version, so it's
# handled specially in run_combine / run_step. Per-exposure steps bind their
# name onto ``_run_per_exposure`` via ``functools.partial``; that runner looks
# up the (module, worker, cfp_key) triple in ``_PER_EXPOSURE_STEPS`` and
# imports the worker lazily when it actually dispatches.
_RUNNERS = {
    'detector1':   _run_detector1,
    'jackknife':   _run_jackknife,
    'persistence': _run_persistence,
    'wisp':        functools.partial(_run_per_exposure, 'wisp'),
    'image2':      functools.partial(_run_per_exposure, 'image2'),
    'edge':        functools.partial(_run_per_exposure, 'edge'),
    'bkg':         functools.partial(_run_per_exposure, 'bkg'),
    'diag_striping': _run_diag_striping,
    'wcs_shift':   _run_wcs_shift,
    'preview':     functools.partial(_run_per_exposure, 'preview'),
    'apply_mask':  functools.partial(_run_per_exposure, 'apply_mask'),
    'spike_mask':  _run_spike_mask,
    'bad_pixel':   _run_bad_pixel,
    'outlier':     _run_outlier,
    # 'resample' handled in run_combine/run_step (needs reduction_version)
}


# ---------------------------------------------------------------------------
# Phase orchestrators
# ---------------------------------------------------------------------------

def _resolve_filters(filters, field):
    if filters is None:
        return list(field.filters)
    return list(filters)


def _resolve_reduction_version(config):
    from campfire_pipeline.common.version import get_reduction_version
    return get_reduction_version()


def _scan_status(field, filters, overwrite=False):
    """Pre-scan canonical exposures for CFP_* keys once per phase.

    Builds a single ``StepStatus`` covering every canonical exposure across
    the requested filters. Detector1's output may not exist yet — the scan
    records empty key sets for missing paths so the skip check naturally
    reports "not done".

    With ``overwrite=True`` we skip the scan and return an empty cache:
    every step is going to run regardless of prior state, and a pre-scanned
    snapshot would go stale mid-phase (fresh-model steps like image2 and
    detector1 strip prior CFP_* keys and non-schema extensions like
    WCS_BAK from disk, but ``StepStatus.mark_all`` only adds keys to the
    cache — it never removes — so the snapshot would falsely report
    already-cleared keys as "still present"). With an empty cache,
    ``StepStatus.has`` falls back to a live ``cfp.has_step`` read for any
    path not yet seen, keeping the in-step check in sync with disk.
    """
    # the field's own key chain: MIRI runs its align and combine through here
    keys = cfp.keyset_for(field).keys
    if overwrite:
        return StepStatus(keys=keys)
    paths = []
    for filt in filters:
        try:
            paths.extend(field.get_exposure_files(filt))
        except RuntimeError:
            # Workspace not set up for this filter directory — skip silently;
            # detector1 will create it.
            continue
    log(f"Pre-scanning CFP_* status for {len(paths)} canonical exposures")
    return StepStatus.scan(paths, keys=keys)


def _prefetch_wisp_templates(field, filters, method='nmf'):
    """Fetch every wisp template the pending work needs, before the fan-out.

    A single-process warm-up so the parallel per-exposure workers read templates
    from ``$CAMPFIRE_ROOT/cache/wisps/`` instead of racing to download the same
    ~16 MB files. The ``(detector, filter)`` set is derived straight from uncal
    filenames (no header reads), matching the ``rootname.split('_')[3]`` detector
    convention the wisp step itself uses.

    Only the *template*-method pairs are warmed: under ``method='nmf'`` the NMF
    templates ship inside the ``nmfwisp`` wheel, so pairs NMF covers are skipped
    here (fetching the ~16 MB STScI templates for them would download reference
    data the run never reads). Pairs NMF can't cover fall back to the template
    method and are still warmed.

    A template the manifest says should exist but that can't be fetched raises
    ``WispTemplateError`` here and aborts the phase — 'wisp enabled + template
    missing' must never degrade to a silently unsubtracted mosaic, which is the
    exact failure this whole cache path exists to kill.
    """
    from campfire_pipeline.nircam import wisp_cache
    from campfire_pipeline.nircam.steps.wisp import _nmf_supports
    pairs = set()
    for filt in filters:
        try:
            uncals = field.get_uncal_files(filt)
        except RuntimeError:
            # Workspace not set up for this filter — nothing to warm.
            continue
        for f in uncals:
            parts = os.path.basename(f).removesuffix('_uncal.fits').split('_')
            if len(parts) > 3 and parts[3].lower() in wisp_cache.WISP_DETECTORS:
                det = parts[3]
                if method == 'nmf' and _nmf_supports(det, filt):
                    continue  # served by the bundled nmfwisp template
                pairs.add((det, filt))
    if not pairs:
        return
    n = wisp_cache.ensure_for_pairs(pairs, legacy_dir=field.wisp_dir)
    if n:
        log(f"Fetched {n} wisp template(s) into the cache")


def run_process(field, config, filters=None, n_processes=1, overwrite=False,
                tiles=None):
    """Run all process-phase steps in order across each filter.

    Per-exposure steps run in parallel via ``dispatch``; the per-filter
    persistence step runs serially since it operates over the whole filter
    set at once.

    Process never aligns an align-enabled field: that is the align phase
    (:func:`run_align`), which runs after it. The exposures process leaves are
    not yet the ones to deploy.

    ``tiles`` restricts the phase to exposures overlapping the named tile(s) —
    ``detector1`` gates on the uncal ``S_REGION`` footprint, and every later
    step inherits the resulting canonical subset — so a single tile can be
    reduced without processing the whole field. ``None`` processes everything.
    """
    from campfire_pipeline.nircam.prefetch import prefetch_process_references
    filters = _resolve_filters(filters, field)
    if tiles:
        # Every step below re-derives the same tile-overlap set via
        # ``get_exposure_files(tiles=)``; the per-path footprint memo makes that
        # scan happen once for the whole phase instead of once per step.
        from campfire_pipeline.nircam.geometry import reset_sregion_cache
        reset_sregion_cache()
    status = _scan_status(field, filters, overwrite=overwrite)
    log(f"=== Process phase: field={field.name}, filters={filters} ===")
    expected = _activate_config_hashes(config, field)
    if not overwrite:
        _reprocess_mismatched(field, filters, status, expected, tiles=tiles)
    prefetch_process_references(field, filters, status=status,
                               overwrite=overwrite)
    active_steps = PROCESS_STEPS
    if any(name == 'wisp' for name, _ in active_steps):
        wisp_method = get_nircam_step_config('wisp', config, field).get(
            'method', 'nmf')
        _prefetch_wisp_templates(field, filters, method=wisp_method)
    for filt in filters:
        log(f"--- Process: {filt} ---")
        for step_name, _ in active_steps:
            _RUNNERS[step_name](field, config, filt, n_processes, overwrite,
                                status, tiles=tiles)


def align_catalogs(align_cfg, refcat_dir):
    """``(absolute, reference)`` paths of a field's two astrometric catalogs.

    ``[<field>.align].absolute`` (``refcat`` is the older name of the same
    key) is the external catalog that places the field on the sky.
    ``[<field>.align].reference`` is optional: a denser catalog in the same
    frame, normally built from the field's own data by
    ``cfpipe nircam refcat build``; ``None`` when the config names none.
    Both are file names in the field's astrometric-catalog directory.
    """
    absolute = align_cfg.get('absolute') or align_cfg.get('refcat')
    reference = align_cfg.get('reference')
    if isinstance(reference, dict):
        raise ValueError(
            "[<field>.align.reference] is a table from an older layout. "
            "`reference` is now the file name of the reference catalog "
            '([<field>.align] reference = "<file>"), and the settings of '
            "`cfpipe nircam refcat build` live in [nircam.align.build].")
    if not absolute and not reference:
        raise ValueError(
            "align config names no catalog. Set [<field>.align].absolute = "
            '"<file>" in fields.toml: a Gaia-tied campfire-refcat-v1 ECSV in '
            "the field's astrometric-catalog directory.")
    return (os.path.join(refcat_dir, absolute) if absolute else None,
            os.path.join(refcat_dir, reference) if reference else None)


def _resolve_align_refcat(align_cfg, refcat_dir):
    """Path of the catalog the field is aligned to: the reference catalog when
    the config names one, else the absolute catalog.

    A named file that does not exist is an error. There is no fallback from a
    missing reference catalog to the absolute one: which catalog the exposures
    are aligned to must follow from the config alone.
    """
    absolute, reference = align_catalogs(align_cfg, refcat_dir)
    path = reference or absolute
    if not os.path.exists(path):
        which = 'reference' if reference else 'absolute'
        hint = (" Build it with `cfpipe nircam refcat build`, or remove the "
                "key to align to the absolute catalog." if reference else "")
        raise FileNotFoundError(
            f"align: the {which} catalog named in the config does not exist: "
            f"{path}.{hint}")
    return path


def _refcat_hash(path):
    """Short content hash of the refcat file, for align-solution provenance and
    staleness detection. Hashing the bytes (not the loaded table) is cheap and
    lets the skip check run before the refcat is even loaded.
    """
    return _file_sha256(path)[:8]


def _algn_refcat_hash(value):
    """The ``rc=`` refcat-hash token from a ``CFP_ALGN`` value string, or None
    (older solutions, or a NOT_ALIGNED sentinel, carry no ``rc=``)."""
    if not value:
        return None
    for tok in str(value).split():
        if tok.startswith('rc='):
            return tok[3:]
    return None


def _align_group_worker(key, members, *, refcat, config, overwrite, status):
    """``dispatch`` worker: align one pool. Module-level for pickling."""
    from campfire_pipeline.nircam.align.apply import align_exposure_group
    return align_exposure_group(members, refcat, key=key, config=config,
                                overwrite=overwrite, status=status)


def _align_visit_worker(key, pools, *, refcat, config, overwrite, status):
    """``dispatch`` worker: align the pools of one visit together. Module-level
    for pickling. Returns one solution per pool."""
    from campfire_pipeline.nircam.align.apply import align_visit_pools
    return align_visit_pools(pools, refcat, key=key, config=config,
                             overwrite=overwrite, status=status)


def _visit_tasks(pools, pending):
    """Group pools by visit for ``pool = "visit"``; return ``(tasks, solved)``.

    A task is ``(visit key, [(pool key, members), ...])``: the same pool (the
    channel, or one module) in every exposure of one visit. A visit with any
    pending pool is solved as a whole, so its exposures always share one recipe;
    *solved* lists every pool that will be (re)solved.
    """
    def visit_of(pool):
        visit = pool.members[0].rootname.split('_')[0]        # jwPPPPPOOOVVV
        suffix = pool.key.split(':', 1)[1] if ':' in pool.key else ''
        return f'{visit}:{suffix}' if suffix else visit

    by_visit = {}
    for p in pools:
        by_visit.setdefault(visit_of(p), []).append(p)
    pending_keys = {p.key for p in pending}
    tasks, solved = [], []
    for visit, members in by_visit.items():
        if not any(p.key in pending_keys for p in members):
            continue
        tasks.append((visit, [(p.key, list(p.members)) for p in members]))
        solved.extend(members)
    return tasks, solved


def _warn_not_aligned(field, failed_groups):
    """Loudly report detectors that failed alignment, and how to resolve them.

    *failed_groups* is a list of ``(pool, rejected_members)`` pairs — a whole
    pool that rejected, or the subset of a SOLVED pool's members the residual
    gate rejected individually.

    Excluding data from the mosaic is never an automatic decision — a NOT_ALIGNED
    exposure is quarantined from every future combine (its raw WCS would double
    sources). Surface the full list at the end of the command and hand the user
    the two levers: retune + re-run (re-attempted automatically), or force-include.
    """
    bar = '!' * 72
    log('')
    log(bar)
    log(f"align: WARNING — {len(failed_groups)} pool(s) have detector(s) that "
        f"FAILED alignment (CFP_ALGN = {cfp.NOT_ALIGNED}).")
    log("These are EXCLUDED from all future mosaics by default (the combine")
    log("quarantine). Omitting data is not automatic — review and resolve first:")
    log('')
    for g, members in failed_groups:
        log(f"  {g.key}  ({len(members)} of {g.n_members} detector(s)):")
        for m in members:
            log(f"      {m.path}")
    log('')
    log("To retry: retune [<field>.align] in fields.toml (e.g. widen "
        "ref_border_arcmin,")
    log("  lower snr_min, raise match_radius / coarse_searchrad, lower "
        "min_matched / min_coverage_arcsec), then re-run")
    log("  `cfpipe nircam align` — NOT_ALIGNED exposures are re-attempted "
        "automatically")
    log("  (no --overwrite needed; already-aligned exposures are left alone).")
    log("To include them as-is (raw WCS, not recommended): "
        "`cfpipe nircam combine --include-unaligned`.")
    log(bar)
    log('')


def _pending_pools(pools, status, overwrite, refcat_hash):
    """Return ``(pending, retry_count)`` — the pools still needing a solve.

    A pool is skipped only when every member carries a *completed, non-rejected*
    ``CFP_ALGN`` **produced by the current refcat** (its stamped ``rc=`` hash
    matches *refcat_hash*). Re-solved on a normal re-run (no ``--overwrite``):
    NOT_ALIGNED pools (the user may have retuned ``[<field>.align]``) and pools
    solved against a now-changed refcat (or by an older, ``rc=``-less
    generation). *retry_count* is how many pending pools are such re-attempts of
    already-stamped work.
    """
    def _member_done(path):
        value = cfp.step_value(path, 'CFP_ALGN')
        return (value != cfp.NOT_ALIGNED
                and _algn_refcat_hash(value) == refcat_hash)

    if overwrite:
        return list(pools), 0
    pending, retry = [], 0
    for p in pools:
        stamped = all(status.has(m.path, 'CFP_ALGN') for m in p.members)
        # Judge EVERY member, not a representative: the residual gate can
        # reject a single detector inside an otherwise solved pool, and that
        # NOT_ALIGNED member must keep the pool pending (re-attempted on a
        # normal re-run) rather than being silently skipped forever.
        if stamped and all(_member_done(m.path) for m in p.members):
            continue
        pending.append(p)
        if stamped:
            retry += 1              # NOT_ALIGNED, stale refcat, or old generation
    return pending, retry


def _run_align(field, config, filtname, n_processes, overwrite, status,
               tiles=None, refcat_path=None):
    """Fit one filter's visits to the catalog, each on its own: the first
    stage of the align phase (:func:`run_align`), and all of it with
    ``tie_visits = false``. Returns the number of pools solved.

    *refcat_path* defaults to the catalog the config names
    (:func:`_resolve_align_refcat`).

    Because filter directories are channel-segregated (SW filters hold SW
    detectors, LW filters LW), grouping this filter's exposures already yields
    one channel. Each exposure is split into module **pools** (unless
    ``pool_modules``), and each pool is tied to the field's Gaia-tied reference
    catalog with a coarse ``rshift`` + gated per-detector fine fit, its corrected
    gwcs written back with a ``CFP_ALGN`` stamp. A no-op when align is disabled.

    ``tiles`` restricts to exposures overlapping the named tile(s). The align
    phase never passes it: an exposure has one WCS and a visit can straddle
    tiles, so align works on the whole field.
    """
    align_cfg = get_nircam_step_config('align', config, field)
    if not align_enabled(config, field):
        return 0

    from campfire_pipeline.imaging.association import (
        build_exposure_groups, split_pools, unsupported_mode_reason,
    )
    from campfire_pipeline.nircam.refcat.io import read_refcat

    groups = build_exposure_groups(field, [filtname], status=status, tiles=tiles)
    if not groups:
        log(f"align: no exposures for {filtname}")
        return 0

    # Observing-mode gating: stop before solving if any exposure in scope is in
    # a mode align does not support (subarray / coronagraph / TSO / WFSS).
    unsupported = [(g, r) for g in groups
                   for r in (unsupported_mode_reason(g.members[0].path),) if r]
    if unsupported:
        listing = "\n".join(f"  {g.key}: {reason}" for g, reason in unsupported)
        raise RuntimeError(
            f"align: {len(unsupported)} exposure(s) in {filtname} are in an "
            f"observing mode align does not support:\n{listing}\n\nExclude them "
            f"(fields.toml [{field.name}].skip, or the reviewer "
            f"excluded_exposures list) and re-run, or select a supported subset "
            f"with --filters / --tiles.")

    if refcat_path is None:
        refcat_path = _resolve_align_refcat(align_cfg, field.refcat_dir)
    pools = split_pools(groups, pool_modules=align_cfg.get('pool_modules', True))
    refcat_hash = _refcat_hash(refcat_path)   # cheap; drives the staleness skip
    pending, retry = _pending_pools(pools, status, overwrite, refcat_hash)
    skipped = len(pools) - len(pending)
    if skipped:
        log(f"align: {skipped}/{len(pools)} pool(s) already aligned for "
            f"{filtname}; skipping (--overwrite to re-solve)")
    if retry:
        log(f"align[{filtname}]: re-attempting {retry} previously-stamped "
            f"pool(s) (NOT_ALIGNED or changed refcat)")
    if not pending:
        return 0

    refcat = read_refcat(refcat_path)
    log(f"align[{filtname}]: refcat={os.path.basename(refcat_path)} "
        f"({len(refcat)} sources, rc={refcat_hash}); solving {len(pending)} "
        f"pool(s)")
    # Resolved once here, not per worker: each worker's first git call over NFS
    # is what degrades to '+unresolved' (#576).
    worker_cfg = {**align_cfg, '_refcat_hash': refcat_hash,
                  '_reduction_version': _resolve_reduction_version(config)}
    pool_mode = str(align_cfg.get('pool', 'visit')).lower()
    if pool_mode not in ('visit', 'exposure'):
        raise ValueError(f"[nircam.align].pool = {pool_mode!r}: expected "
                         f"'visit' or 'exposure'")
    if pool_mode == 'visit':
        # The exposures of a visit are fitted to each other, then to the
        # reference catalog as one body; anything that cannot go that way is
        # fitted on its own, as with pool = "exposure".
        tasks, pending = _visit_tasks(pools, pending)
        log(f"align[{filtname}]: {len(pending)} pool(s) in {len(tasks)} visit(s)")
        nested = dispatch(_align_visit_worker, tasks, n_processes=n_processes,
                          use_starmap=True, refcat=refcat, config=worker_cfg,
                          overwrite=True, status=status)
        results = [r for group in nested if group for r in group]
    else:
        tasks = [(p.key, list(p.members)) for p in pending]
        results = dispatch(_align_group_worker, tasks, n_processes=n_processes,
                           use_starmap=True, refcat=refcat, config=worker_cfg,
                           overwrite=overwrite, status=status)

    # Workers stamped CFP_ALGN on disk in child processes; sync the parent cache
    # so a later step/phase in the same run sees the fresh stamps.
    for p in pending:
        status.mark_all([m.path for m in p.members], 'CFP_ALGN')

    # A NOT_ALIGNED detector is quarantined from every future mosaic (the
    # combine quarantine). That must never be silent — surface it loudly with
    # the levers to resolve it. Covers both whole-pool rejections and single
    # detectors the residual gate rejected inside an otherwise SOLVED pool.
    by_key = {p.key: p for p in pending}
    failed = []
    for r in results:
        if r is None or getattr(r, 'key', None) not in by_key:
            continue
        pool = by_key[r.key]
        if getattr(r, 'status', None) == 'NOT_ALIGNED':
            failed.append((pool, list(pool.members)))
            continue
        rejected = {d.detector for d in getattr(r, 'detectors', [])
                    if not getattr(d, 'aligned', True)}
        if rejected:
            failed.append((pool, [m for m in pool.members
                                  if m.detector in rejected]))
    if failed:
        _warn_not_aligned(field, failed)
    return len(pending)


def _tie_read_worker(path, snr_min, untie):
    """``dispatch`` worker: one exposure's detections for the tie."""
    from campfire_pipeline.imaging.align.tie import read_exposure
    return read_exposure(path, snr_min=snr_min, untie=untie)


def _apply_tie_worker(path, wcs_map, refcat_hash):
    """``dispatch`` worker: apply a visit-tie map to one exposure."""
    from campfire_pipeline.nircam.align.apply import apply_tie_map
    apply_tie_map(path, wcs_map, refcat_hash)
    return path


def tie_state_path(field, filtname):
    """The record of a filter's last visit tie: its unit table, with what went
    into it. In the field's astrometric-catalog directory, under ``tie/``."""
    return os.path.join(field.refcat_dir, 'tie',
                        f"{field.name}_{filtname}_tie_units.ecsv")


def _tie_fingerprint(names, refcat_hash, tie_cfg):
    """What a visit tie depends on: the exposures in it, the catalog and the
    tie settings. The catalog hash stamped on each exposure cannot say that
    the *set* of exposures changed; this does."""
    token = json.dumps({'exposures': sorted(names), 'refcat': refcat_hash,
                        'config': {k: tie_cfg[k] for k in sorted(tie_cfg)}},
                       sort_keys=True, default=str)
    return hashlib.sha256(token.encode()).hexdigest()[:16]


def _read_tie_exposures(paths, snr_min, n_processes, untie=False):
    """``[(path, detections)]`` for the aligned exposures among *paths*; with
    *untie*, at their pre-tie positions (``tie.read_exposure``)."""
    tasks = [(p, float(snr_min), bool(untie)) for p in paths]
    read = dispatch(_tie_read_worker, tasks, n_processes=n_processes,
                    use_starmap=True)
    return [(p, e) for p, e in zip(paths, read) if e is not None]


def _tie_filter(field, align_cfg, filtname, refcat_path, n_processes,
                force=False):
    """Tie the visits of one filter to each other and apply the result: the
    second stage of the align phase (``align/tie.py``).

    Every aligned exposure of the filter that the field has not excluded
    (skip list, reviewer exclusions) enters the tie. The tie gives one linear
    map per visit, relative to where the per-visit fit of stage 1 put its
    exposures: detections are read at their pre-tie positions, so the result
    does not depend on earlier ties and the same inputs give the same maps. A
    visit is rewritten (``apply.apply_tie_map``) when its new map differs from
    the one its exposures carry by more than
    ``[nircam.align.tie].tolerance`` mas anywhere on its sources; otherwise
    it is left alone, byte for byte.

    The tie is skipped when nothing it depends on has changed since the last
    one (:func:`_tie_fingerprint`), unless *force* (a visit was just re-fitted
    to the catalog, or ``--overwrite``).
    """
    from astropy.table import Table

    from campfire_pipeline.imaging.align import tie as _tie
    from campfire_pipeline.imaging.align import tiemap
    from campfire_pipeline.nircam.refcat.io import read_refcat

    tie_cfg = {**_tie.DEFAULTS, **(align_cfg.get('tie') or {})}
    tolerance = float(tie_cfg.get('tolerance', 0.1))
    pairs = _read_tie_exposures(field.get_exposure_files(filtname),
                                tie_cfg['snr_min'], n_processes, untie=True)
    if not pairs:
        log(f"tie[{filtname}]: no aligned exposures; nothing to tie")
        return None
    refcat_hash = _refcat_hash(refcat_path)
    fingerprint = _tie_fingerprint(
        [os.path.basename(p) for p, _ in pairs], refcat_hash, tie_cfg)
    state = tie_state_path(field, filtname)
    if not force and os.path.exists(state):
        try:
            previous = Table.read(state, format='ascii.ecsv').meta.get('fingerprint')
        except Exception:  # noqa: BLE001 — an unreadable record means re-tie
            previous = None
        if previous == fingerprint:
            log(f"tie[{filtname}]: {len(pairs)} exposures, catalog and settings "
                f"unchanged since the last tie; skipping")
            return None

    result = _tie.tie_field([e for _, e in pairs], read_refcat(refcat_path),
                            field_name=f"{field.name}/{filtname}", config=tie_cfg)
    units = result.units
    maps = tiemap.unit_maps(units, getattr(result, 'detectors', None))
    by_module = str(tie_cfg['unit']).lower() == 'module'
    # how far each visit's new map (with its detector's shift, where the tie
    # solved one) is from the one its exposures carry
    change = {str(u): 0.0 for u in units['unit']}
    for _, e in pairs:
        key = _tie.unit_key_of(e, by_module)
        if len(e['ra']):
            change[key] = max(change[key], float(np.max(tiemap.difference_mas(
                e['ra'], e['dec'], tiemap.map_of(maps, e, by_module),
                e.get('tie_map')))))
    moved = {u for u, c in change.items() if c > tolerance}
    tasks = [(p, tiemap.map_of(maps, e, by_module), refcat_hash) for p, e in pairs
             if _tie.unit_key_of(e, by_module) in moved]
    log(f"tie[{filtname}]: {len(moved)} of {len(units)} visit(s) changed by "
        f"more than {tolerance:g} mas; rewriting {len(tasks)} exposure(s)"
        + (f": {', '.join(sorted(moved)[:12])}"
           f"{' ...' if len(moved) > 12 else ''}" if moved else ''))
    if tasks:
        dispatch(_apply_tie_worker, tasks, n_processes=n_processes,
                 use_starmap=True)

    # Recorded only now: an interrupted run leaves no record, so the next one
    # ties again from wherever the exposures are.
    units['change_mas'] = [change[str(u)] for u in units['unit']]
    units['applied'] = [str(u) in moved for u in units['unit']]
    units.meta.update(
        fingerprint=fingerprint, filter=filtname,
        refcat=os.path.basename(refcat_path), refcat_rc=refcat_hash,
        tolerance_mas=tolerance, n_exposures=len(pairs),
        tie={k: (list(v) if isinstance(v, tuple) else v)
             for k, v in result.stats.items()})
    os.makedirs(os.path.dirname(state), exist_ok=True)
    units.write(state, format='ascii.ecsv', overwrite=True)
    det_state = state.replace('_tie_units.ecsv', '_tie_detectors.ecsv')
    if getattr(result, 'detectors', None) is not None:
        result.detectors.write(det_state, format='ascii.ecsv', overwrite=True)
    elif os.path.exists(det_state):
        os.remove(det_state)
    return units


def run_align(field, config, filters=None, n_processes=1, overwrite=False,
              status=None):
    """The align phase: after process, before combine
    (``cfpipe nircam align``, ``run --align``).

    One filter at a time, over the whole field:

    1. each visit is fitted to the catalog on its own (:func:`_run_align`);
    2. with ``[nircam.align].tie_visits`` (the default) the filter's visits are
       tied to each other and the per-visit maps applied
       (:func:`_tie_filter`). ``tie_visits = false`` stops after stage 1.

    The catalog is the one the config names (:func:`_resolve_align_refcat`):
    the reference catalog when there is one, else the absolute catalog. Align
    never builds a catalog; ``cfpipe nircam refcat build`` does, on request.

    Detections are stored with each exposure and reused, so a re-align (a new
    catalog, a changed set of exposures) costs the fits, not the detection.
    """
    filters = _resolve_filters(filters, field)
    align_cfg = get_nircam_step_config('align', config, field)
    if not align_enabled(config, field):
        log(f"align: not enabled for field '{field.name}' "
            f"([<field>.align].enabled); nothing to do")
        return
    refcat_path = _resolve_align_refcat(align_cfg, field.refcat_dir)
    tie_visits = bool(align_cfg.get('tie_visits', True))
    if status is None:
        status = _scan_status(field, filters, overwrite=overwrite)
    log(f"=== Align phase: field={field.name}, filters={filters}, "
        f"catalog={os.path.basename(refcat_path)}, "
        f"tie_visits={tie_visits} ===")
    for filt in filters:
        log(f"--- Align: {filt} ---")
        solved = _run_align(field, config, filt, n_processes, overwrite,
                            status, refcat_path=refcat_path)
        if tie_visits:
            _tie_filter(field, align_cfg, filt, refcat_path, n_processes,
                        force=bool(solved) or overwrite)


# ---------------------------------------------------------------------------
# Reference catalog build (cfpipe nircam refcat build)
# ---------------------------------------------------------------------------

def _reference_scratch_dir(field):
    """Scratch tree of the reference-catalog build: beside the field's
    per-filter work directories, ``products/nircam_work/<field>/_reference/``."""
    return os.path.join(os.path.dirname(field.filter_dir('x', work=True)),
                        '_reference')


def _build_fingerprint(paths, absolute_hash, tie_cfg, build_cfg,
                       centroid_arcsec, tiles):
    """What a reference-catalog build's extracted tiles depend on: the
    exposures (name, size and modification time, so a re-processed or
    re-aligned exposure counts as changed), the absolute catalog, and the tie
    and build settings."""
    def _stat(p):
        st = os.stat(p)
        return [os.path.basename(p), st.st_size, st.st_mtime_ns]
    token = json.dumps(
        {'exposures': sorted(_stat(p) for p in paths),
         'absolute': absolute_hash,
         'tie': {k: tie_cfg[k] for k in sorted(tie_cfg)},
         'build': {k: build_cfg[k] for k in sorted(build_cfg)},
         'centroid': centroid_arcsec, 'tiles': list(tiles)},
        sort_keys=True, default=str)
    return hashlib.sha256(token.encode()).hexdigest()[:16]


def _reference_tiles(field):
    """The tiles the reference catalog is extracted on: the field's fiducial
    set (tiles sharing one tangent point and rotation that span the field),
    else every tile."""
    fiducial = field.fiducial_tile_set()
    return list(fiducial) if fiducial else list(field.tiles.keys())


def build_reference_catalog(field, config, n_processes=1, overwrite=False,
                            keep_scratch=False):
    """Build the field's reference catalog from its own data
    (``cfpipe nircam refcat build``). Returns the catalog's path.

    Explicit, never triggered by another step. The reference filters
    (``[nircam.align.build].filters``) must already be aligned
    (``cfpipe nircam align``); then:

    1. **Joint solve.** Their visits are tied together across the filters
       (``align/tie.py``), against the absolute catalog, so the filters share
       one frame. The solution, one linear map per visit and filter relative
       to where the exposures are now, is written to
       ``<scratch>/joint_units.ecsv``. It is not written to the exposures.
    2. **Combine, internally.** On a scratch view of the field
       (``Field.scratch_view``): bad pixels and outliers go to the view's own
       flag files, each carrying its exposure's map, and the drizzle applies
       the map in memory. No exposure is written or copied, and nothing the
       ordinary combine reuses comes from here.
    3. **Extract.** One fiducial tile at a time, the reference filters are
       drizzled, stacked with inverse-variance weights, the sources extracted
       and the tile's mosaics deleted, so a field of many tiles needs the disk
       and memory of one. An interrupted build resumes at the next tile.
    4. **Merge** the tiles, then with the absolute catalog
       (``refcat/reference.py``); each row carries its position error
       (``pos_err``).

    The catalog is an ordinary catalog file. Align uses it once the field
    config names it; the line to add is logged.
    """
    import shutil

    from astropy.table import Table

    from campfire_pipeline.imaging.align import tie as _tie
    from campfire_pipeline.imaging.align import tiemap
    from campfire_pipeline.nircam.refcat import reference as _ref
    from campfire_pipeline.nircam.refcat.extract import extract_from_mosaic
    from campfire_pipeline.nircam.refcat.io import (
        make_meta, read_refcat, write_refcat,
    )

    align_cfg = get_nircam_step_config('align', config, field)
    build_cfg = _ref.settings(align_cfg)
    # The catalog is centroided like the exposures that are aligned to it:
    # the same fixed window, converted from detector pixels to sky.
    from campfire_pipeline.nircam.constants import LW_FILTERS
    _det_scale = (0.063 if any(f in LW_FILTERS for f in build_cfg['filters'])
                  else 0.031)
    centroid_arcsec = float(align_cfg.get('centroid_sigma') or 0) * _det_scale
    ref_filters = build_cfg['filters']
    if not ref_filters:
        raise ValueError("[nircam.align.build].filters is empty")
    for step in ('outlier', 'resample'):
        _require_campfire_engine(get_nircam_step_config(step, config, field), step)
    absolute_path, _ = align_catalogs(align_cfg, field.refcat_dir)
    if not absolute_path or not os.path.exists(absolute_path):
        raise FileNotFoundError(
            f"refcat build: the absolute catalog ([<field>.align].absolute) "
            f"does not exist: {absolute_path}")
    out = os.path.join(field.refcat_dir,
                       _ref.catalog_name(align_cfg, field.name))
    if os.path.exists(out) and not overwrite:
        raise FileExistsError(
            f"refcat build: {out} exists. Pass --overwrite to replace it "
            f"(align then re-solves every exposure against the new catalog).")

    # --- 1. joint solve over the reference filters ---------------------------
    tie_cfg = {**_tie.DEFAULTS, **(align_cfg.get('tie') or {})}
    paths = {f: field.get_exposure_files(f) for f in ref_filters}
    pairs = _read_tie_exposures([p for f in ref_filters for p in paths[f]],
                                tie_cfg['snr_min'], n_processes)
    n_all = sum(len(v) for v in paths.values())
    if not pairs:
        raise RuntimeError(
            f"refcat build: none of the {n_all} exposures of {ref_filters} is "
            f"aligned. Run `cfpipe nircam align --field {field.name} "
            f"--filters {','.join(ref_filters)}` first.")
    if len(pairs) < n_all:
        log(f"refcat build: {n_all - len(pairs)} of {n_all} exposures of "
            f"{ref_filters} are not aligned and are left out")
    log(f"=== Reference catalog build: field={field.name}, "
        f"filters={ref_filters}, {len(pairs)} exposures ===")
    result = _tie.tie_field([e for _, e in pairs], read_refcat(absolute_path),
                            field_name=f"{field.name}/build", config=tie_cfg)
    maps = tiemap.unit_maps(result.units, getattr(result, 'detectors', None))
    by_module = str(tie_cfg['unit']).lower() == 'module'
    wcs_maps = {f: {} for f in ref_filters}        # per filter, by file name
    for p, e in pairs:
        wcs_maps[e['filt']][os.path.basename(p)] = \
            tiemap.map_of(maps, e, by_module)

    scratch_dir = _reference_scratch_dir(field)
    view = field.scratch_view(scratch_dir, ref_filters)
    result.units.write(os.path.join(scratch_dir, 'joint_units.ecsv'),
                       format='ascii.ecsv', overwrite=True)
    # Tiles extracted by an earlier build are reused only if that build had
    # the same inputs and settings; otherwise its tiles and mosaics go.
    fingerprint = _build_fingerprint(
        [p for p, _ in pairs], _refcat_hash(absolute_path), tie_cfg, build_cfg,
        centroid_arcsec, _reference_tiles(field))
    fp_path = os.path.join(scratch_dir, 'build_inputs.txt')
    previous = None
    if os.path.exists(fp_path):
        with open(fp_path) as fh:
            previous = fh.read().strip()
    if previous != fingerprint:
        stale = glob.glob(os.path.join(scratch_dir, 'extracted_*.ecsv'))
        for filt in ref_filters:
            stale += glob.glob(os.path.join(view.filter_dir(filt), 'mosaic_*'))
        for path in stale:
            os.remove(path)
        if stale:
            log(f"refcat build: inputs or settings changed since the last "
                f"build; discarding {len(stale)} file(s) it left in scratch")
        with open(fp_path, 'w') as fh:
            fh.write(fingerprint + '\n')

    # --- 2. flags of the internal combine --------------------------------------
    reduction_version = _resolve_reduction_version(config)
    status = _scan_status(view, ref_filters, overwrite=False)
    for filt in ref_filters:
        log(f"refcat build: {filt}: bad pixels, outliers")
        view.prepare_flags(filt, status=status, exclude_not_aligned=True,
                           fuse_spike=_spike_fuse(view, config),
                           wcs_maps=wcs_maps[filt])
        _run_bad_pixel(view, config, filt, n_processes, False, status)
        _run_outlier(view, config, filt, n_processes, False, status)

    # --- 3. drizzle, stack, extract, one tile at a time ------------------------
    mag_range = tuple(build_cfg['mag_range']) if build_cfg['mag_range'] else None
    stack_dir = os.path.join(field.refcat_dir, 'reference_stack')
    tables, tiles_used = [], {}
    for tile in _reference_tiles(field):
        # A tile already extracted by an interrupted run is not drizzled again.
        done = os.path.join(scratch_dir, f"extracted_{tile}.ecsv")
        if os.path.exists(done):
            table = Table.read(done, format='ascii.ecsv')
            log(f"refcat build: tile {tile}: {len(table)} sources (already "
                f"extracted)")
            tables.append(table)
            tiles_used[tile] = dict(table.meta.get('reference_tile', {}))
            continue
        for filt in ref_filters:
            _run_resample(view, config, filt, n_processes, False, status,
                          reduction_version, tiles=[tile])
        found = [(f, _ref.find_mosaic(view, f, tile)) for f in ref_filters]
        found = [(f, pr) for f, pr in found if pr is not None]
        if not found:
            continue
        sci = os.path.join(stack_dir, f"{field.name}_reference_stack_{tile}_sci.fits")
        err = sci[:-len('_sci.fits')] + '_err.fits'
        log(f"refcat build: tile {tile}: stacking {[f for f, _ in found]}")
        _ref.stack_mosaics([pr for _, pr in found], sci, err)
        table, _info = extract_from_mosaic(
            sci, err_path=err, snr_thresh=float(build_cfg['snr_thresh']),
            minarea=int(build_cfg['minarea']), snr_min=float(build_cfg['snr_min']),
            mag_range=mag_range, centroid_sigma_arcsec=centroid_arcsec)
        log(f"refcat build: tile {tile}: {len(table)} sources extracted")
        tiles_used[tile] = {'filters': [f for f, _ in found], 'n': len(table)}
        table.meta['reference_tile'] = tiles_used[tile]
        table.write(done, format='ascii.ecsv', overwrite=True)
        tables.append(table)
        for filt in ref_filters:      # the stack is kept, the mosaics are not
            for path in glob.glob(os.path.join(
                    view.filter_dir(filt), f"mosaic_*_{tile}_*")):
                os.remove(path)
    if not tables:
        raise RuntimeError(
            f"refcat build: no mosaic of {ref_filters} could be made for "
            f"field '{field.name}' (tiles {_reference_tiles(field)}).")

    # --- 4. merge ---------------------------------------------------------------
    extracted = _ref.merge_tiles(tables, float(build_cfg['tile_radius']))
    merged, info = _ref.merge_with_absolute(
        extracted, read_refcat(absolute_path),
        merge_radius=float(build_cfg['merge_radius']),
        keep_stars=bool(build_cfg['keep_stars']),
        sig_extracted=float(build_cfg['sig_extracted']),
        sig_absolute=float(tie_cfg['sig_catalog']))
    params = {k: build_cfg[k] for k in ('snr_thresh', 'minarea', 'snr_min',
                                        'mag_range', 'merge_radius',
                                        'keep_stars', 'sig_extracted')}
    params.update(
        centroid_sigma_arcsec=centroid_arcsec,
        filters=ref_filters, tiles=tiles_used,
        n_exposures={f: len(view.get_exposure_files(f, work=True))
                     for f in ref_filters},
        absolute=os.path.basename(absolute_path),
        absolute_rc=_refcat_hash(absolute_path), summary=info,
        joint_tie={k: (list(v) if isinstance(v, tuple) else v)
                   for k, v in result.stats.items()})
    merged.meta.update(make_meta(
        field.name, 'merge', params=params,
        notes='field reference catalog (cfpipe nircam refcat build): sources '
              'extracted from the inverse-variance stack of the reference '
              "filters' mosaics, drizzled with a joint visit tie of those "
              'filters, merged with the absolute catalog'))
    write_refcat(merged, out, overwrite=True)
    _ref.log_summary(field.name, info)
    log(f"refcat build: wrote {out}")
    log("refcat build: to align the field to it, add this line to "
        f"[{field.name}.align] in fields.toml and run `cfpipe nircam align`:")
    log(f'    reference = "{os.path.basename(out)}"')
    if not keep_scratch:
        shutil.rmtree(scratch_dir, ignore_errors=True)
    return out


def run_combine(field, config, filters=None, n_processes=1, overwrite=False,
                tiles=None, epoch=None, include_unaligned=False,
                allow_unhashed=False, allow_config_mismatch=False):
    """Run all combine-phase steps in order across each filter.

    ``tiles`` scopes the *whole* combine phase to exposures overlapping the
    named tile(s): apply_mask, bad_pixel, outlier, and resample all see only
    the overlapping subset. This is what lets a single tile be combined without
    touching the rest of the field (e.g. an A/B reduction), and it pairs with a
    tile-scoped ``run_process`` (whose align step only ever produced the subset
    canonicals). **Caveat:** restricting the ensemble steps truncates outlier's
    cross-visit median pool and bad_pixel's per-detector stacks, so a
    tile-scoped mosaic may differ at tile boundaries from the same tile built
    with the whole field — a tile-scoped run is a distinct input set by design.
    ``None`` (the default) runs the full field and is unchanged.

    ``epoch`` scopes the whole combine phase to one named epoch's exposure
    subset (fields.toml ``[<field>.epochs.<name>]``) in the same way ``tiles``
    does, and the resulting mosaics carry the epoch name as a trailing filename
    segment. The same ensemble-truncation caveat applies: an epoch mosaic is
    reduced from only the epoch's exposures by design. ``None`` (the default)
    uses the full field with no epoch segment.

    Combine refuses inputs whose process-step config hashes differ from the
    current config (``allow_config_mismatch`` overrides) or that carry none
    (``allow_unhashed``): see :func:`_check_combine_config`.
    """
    filters = _resolve_filters(filters, field)
    reduction_version = _resolve_reduction_version(config)
    # Always a real scan here, whatever ``overwrite`` says: the config check
    # reads the canonical exposures' hashes, which combine never rewrites.
    status = _scan_status(field, filters)
    expected = _activate_config_hashes(config, field)
    # For an align-enabled field, quarantine NOT_ALIGNED exposures from the
    # ensemble (they'd drizzle with a raw WCS). --include-unaligned overrides.
    exclude_not_aligned = (align_enabled(config, field)
                           and not include_unaligned)
    _check_combine_config(field, filters, status, expected, tiles=tiles,
                          epoch=epoch, allow_unhashed=allow_unhashed,
                          allow_mismatch=allow_config_mismatch,
                          exclude_not_aligned=exclude_not_aligned)
    if overwrite:
        status = _scan_status(field, filters, overwrite=True)
    flags = {'include_unaligned': bool(include_unaligned),
             'allow_unhashed': bool(allow_unhashed),
             'allow_config_mismatch': bool(allow_config_mismatch)}

    log(f"=== Combine phase: field={field.name}, filters={filters}"
        f"{f', epoch={epoch}' if epoch else ''} ===")
    for filt in filters:
        log(f"--- Combine: {filt} ---")
        for step_name, _ in COMBINE_STEPS:
            if step_name == 'spike_mask':
                # apply_mask and spike_mask write the canonical (CFMASK /
                # CFSPIKE extensions only); spike_mask is the last thing to
                # touch the frozen canonical this phase. Then bring the flag
                # files the ensemble steps write up to date (reset where the
                # canonical has changed) and load their stamps into the status
                # cache. The masks are applied when an exposure is read.
                _RUNNERS[step_name](field, config, filt, n_processes,
                                    overwrite, status, tiles=tiles, epoch=epoch)
                field.prepare_flags(filt, status=status, overwrite=overwrite,
                                    exclude_not_aligned=exclude_not_aligned,
                                    fuse_spike=_spike_fuse(field, config),
                                    reset=_stale_flags(
                                        field, filt, expected,
                                        tiles=tiles, epoch=epoch))
            elif step_name == 'resample':
                _run_resample(field, config, filt, n_processes, overwrite,
                              status, reduction_version, tiles=tiles,
                              epoch=epoch, flags=flags)
            else:
                _RUNNERS[step_name](field, config, filt, n_processes, overwrite,
                                    status, tiles=tiles, epoch=epoch)


def run_step(step_name, field, config, filters=None, n_processes=1,
             overwrite=False, tiles=None, epoch=None, allow_unhashed=False,
             allow_config_mismatch=False):
    """Run a single named step across the field's filters.

    Used by the per-step CLI commands (``cfpipe nircam <step>``). ``tiles``
    restricts the step to exposures overlapping the named tile(s); for
    ``resample`` it additionally scopes which mosaics are built. The per-step
    CLI commands other than ``resample`` don't expose ``--tiles``, so they pass
    ``None`` and run over the full field. ``epoch`` is only meaningful for
    ``resample`` (the only per-step command exposing ``--epoch``): it subsets
    the drizzle inputs and labels the mosaics.
    """
    if step_name not in STEP_NAMES:
        raise ValueError(
            f"Unknown step '{step_name}'. Known: {STEP_NAMES}"
        )

    filters = _resolve_filters(filters, field)
    if step_name == 'align':
        run_align(field, config, filters=filters, n_processes=n_processes,
                  overwrite=overwrite)
        return
    status = _scan_status(field, filters, overwrite=overwrite)
    log(f"=== Step '{step_name}': field={field.name}, filters={filters} ===")
    expected = _activate_config_hashes(config, field)
    check_status = status
    if step_name == 'resample':
        # A standalone resample writes mosaic manifests, so it honours the same
        # config check as the full combine phase.
        check_status = status if not overwrite else _scan_status(field, filters)
        _check_combine_config(field, filters, check_status, expected,
                              tiles=tiles, epoch=epoch,
                              allow_unhashed=allow_unhashed,
                              allow_mismatch=allow_config_mismatch,
                              exclude_not_aligned=align_enabled(config, field))
    if step_name in _CRDS_STEPS:
        from campfire_pipeline.nircam.prefetch import prefetch_process_references
        prefetch_process_references(field, filters, status=status,
                                    overwrite=overwrite)

    # A standalone ensemble step honours the same NOT_ALIGNED quarantine as the
    # full combine phase for align-enabled fields (no --include-unaligned escape
    # hatch on the per-step CLI — the full `combine` command is where you opt in).
    exclude_not_aligned = align_enabled(config, field)

    for filt in filters:
        # A standalone combine ensemble step needs the flag files present and
        # current before it runs. ``--overwrite`` resets them only for
        # bad_pixel, the first step that writes them: a forced outlier or
        # resample redoes its own work on top of the earlier steps' flags.
        if step_name == 'resample':
            # A standalone resample runs none of the combine steps before it,
            # so it never resets a flag file (that would drop its outlier
            # stamp and leave the exposure out of the mosaic) and it refuses
            # inputs those steps left under another config.
            _check_resample_inputs(field, config, filt, expected, check_status,
                                   tiles=tiles, epoch=epoch,
                                   allow_unhashed=allow_unhashed,
                                   allow_mismatch=allow_config_mismatch)
            field.prepare_flags(filt, status=status,
                                exclude_not_aligned=exclude_not_aligned,
                                fuse_spike=_spike_fuse(field, config),
                                keep_spike_setting=True)
        elif step_name in _COMBINE_WORK_STEPS:
            field.prepare_flags(filt, status=status,
                                overwrite=overwrite and step_name == 'bad_pixel',
                                exclude_not_aligned=exclude_not_aligned,
                                fuse_spike=_spike_fuse(field, config),
                                reset=_stale_flags(field, filt, expected,
                                                   tiles=tiles, epoch=epoch))
        if step_name == 'resample':
            reduction_version = _resolve_reduction_version(config)
            _run_resample(field, config, filt, n_processes, overwrite,
                          status, reduction_version, tiles=tiles, epoch=epoch,
                          flags={'allow_unhashed': bool(allow_unhashed),
                                 'allow_config_mismatch':
                                     bool(allow_config_mismatch)})
        else:
            _RUNNERS[step_name](field, config, filt, n_processes, overwrite,
                                status, tiles=tiles)
