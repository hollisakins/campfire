"""
What every imaging instrument's orchestrator shares.

An orchestrator runs an instrument's steps over a field (``nircam/orchestrate.py``,
``miri/orchestrate.py``, ``roman/orchestrate.py``). The parts that do not
depend on which steps those are live here:

- the config check: which exposures were made under the current step
  settings (:func:`config_state`), which must be reprocessed
  (:func:`reprocess_mismatched`) or left alone (:func:`held_exposures`), and
  whether a combine may use them (:func:`check_combine_config`);
- the same for combine flag files (:func:`flag_config_state`,
  :func:`stale_flags`);
- which exposures a step still has to do (:func:`filter_pending`,
  :func:`filter_pending_masks`) and the scan of what is done
  (:func:`scan_status`);
- :func:`dispatch`, which carries the active config hashes into worker
  processes;
- small readers used by more than one instrument's align and outlier runs;
- the steps every instrument's combine has (:func:`run_apply_mask`,
  :func:`run_outlier`, :func:`run_resample` and the manifest provenance it
  records);
- the combine phase (:func:`run_combine`) and the run of one step
  (:func:`run_step`), which read the chain from the field's instrument
  (``imaging/instrument.py``).

The process and align phases (``run_process``, ``run_align``) are still each
instrument's.
"""

import functools
import glob
import hashlib
import os
import warnings

from astropy.io import fits

from campfire_pipeline.common import cfp
from campfire_pipeline.common.io import log
from campfire_pipeline.common.parallel import dispatch as _dispatch
from campfire_pipeline import instruments
from campfire_pipeline.config import (
    align_enabled, get_step_config, hashed_steps, step_config_hashes,
)
from campfire_pipeline.imaging.status import StepStatus


def dispatch(func, tasks, **kwargs):
    """``common.parallel.dispatch`` that carries the active config hashes into
    every worker process, so the step cards a worker stamps are paired with
    their ``CFH_*`` hash (see ``common/cfp.py``)."""
    return _dispatch(func, tasks, initializer=cfp.set_config_hashes,
                     initargs=(cfp.config_hashes(),), **kwargs)


def cli_name(field):
    """The ``cfpipe <instrument>`` command group that reduces *field*."""
    return getattr(field, 'instrument', 'nircam')


class ConfigMismatchError(RuntimeError):
    """Combine was asked to use exposures whose config hashes do not match the
    current config (or that carry none) without the matching override."""


def activate_config_hashes(config, field):
    """Register the current config's hashes for stamping; return the expected
    ``{CFP key: hash or None}`` (None = the config switches the step off)."""
    expected = step_config_hashes(config, field)
    cfp.set_config_hashes(expected)
    return expected


def config_state(status, path, expected, keys, table=None):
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


def uncal_roots(field, filt, tiles=None):
    """Root names of the exposures of *filt* whose uncal file is on disk."""
    return {os.path.basename(u).removesuffix('_uncal.fits')
            for u in field.get_uncal_files(filt, tiles=tiles)}


def reprocess_mismatched(field, filters, status, expected, tiles=None,
                          source_roots=uncal_roots, source='uncal files'):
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
            mismatched, unhashed = config_state(status, path, expected,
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


def held_exposures(field, exposures, status, overwrite=False):
    """The members of *exposures* an ensemble process step must leave as they
    are: processed under another config, and not queued for reprocessing by
    :func:`reprocess_mismatched` (outside the run's tiles, or their source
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
            if config_state(status, p, expected, keys, table)[0]]


def check_combine_config(field, filters, status, expected, tiles=None,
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
    is the reducer's call (see :func:`warn_mixed_calibration`).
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
            bad, none = config_state(status, path, expected, keys, table)
            if bad:
                mismatched.setdefault(filt, []).append(path)
            elif none:
                unhashed.setdefault(filt, []).append(path)

    def _summary(by_filter):
        return ', '.join(f'{f}: {len(v)}' for f, v in sorted(by_filter.items()))

    warn_mixed_calibration(calibration)
    problems = []
    if mismatched:
        msg = (f"{sum(map(len, mismatched.values()))} exposure(s) were "
               f"processed under a different config ({_summary(mismatched)})")
        if allow_mismatch:
            log(f"combine: WARNING — {msg}; combining anyway "
                f"(--allow-config-mismatch)")
        else:
            problems.append(
                f"{msg}. Run `cfpipe {cli_name(field)} process --field "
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
                f"`cfpipe {cli_name(field)} process --overwrite`.")
    if problems:
        raise ConfigMismatchError("combine: " + " ".join(problems))


def warn_mixed_calibration(calibration):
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


def flag_config_state(field, filtname, expected, tiles=None, epoch=None):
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
    from campfire_pipeline.imaging import flags as _flags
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


def stale_flags(field, filtname, expected, announce=True, tiles=None,
                 epoch=None):
    """Basenames of exposures whose combine flag files do not reflect the
    current bad_pixel / outlier config, so :meth:`Field.prepare_flags` resets
    them and the ensemble steps run again under it: the ones made under
    another config, and the ones whose stamps carry no hash (the config they
    were made under is unknown, and the mosaic manifest must not record the
    current one for them). See :func:`flag_config_state`.
    """
    mismatched, unhashed = flag_config_state(field, filtname, expected,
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


def detector_sorted(paths):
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


def group_by_visit(exposure_files):
    """Return ``{visit: [paths...]}`` keyed on the leading ``jw...`` token."""
    visits = {}
    for f in exposure_files:
        visit = os.path.basename(f).split('_')[0]
        visits.setdefault(visit, []).append(f)
    return visits


def visit_membership_matches(manifest, visit, visit_files):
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


def read_sregions(exposure_files):
    """Return S_REGION header strings parallel to ``exposure_files``."""
    sregions = []
    for f in exposure_files:
        with fits.open(f, memmap=False) as hdul:
            with warnings.catch_warnings():
                warnings.simplefilter('ignore')
                sregions.append(hdul[1].header['S_REGION'])
    return sregions


def filter_pending(step_name, exposures, cfp_key, status, overwrite):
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


def filter_pending_masks(exposures, field, overwrite):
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


def file_sha256(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def resolve_filters(filters, field):
    if filters is None:
        return list(field.filters)
    return list(filters)


def resolve_reduction_version(config):
    from campfire_pipeline.common.version import get_reduction_version
    return get_reduction_version()


def scan_status(field, filters, overwrite=False):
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


def refcat_hash(path):
    """Short content hash of the refcat file, for align-solution provenance and
    staleness detection. Hashing the bytes (not the loaded table) is cheap and
    lets the skip check run before the refcat is even loaded.
    """
    return file_sha256(path)[:8]


def algn_refcat_hash(value):
    """The ``rc=`` refcat-hash token from a ``CFP_ALGN`` value string, or None
    (older solutions, or a NOT_ALIGNED sentinel, carry no ``rc=``)."""
    if not value:
        return None
    for tok in str(value).split():
        if tok.startswith('rc='):
            return tok[3:]
    return None


def _tie_read_worker(path, snr_min, untie):
    """``dispatch`` worker: one exposure's detections for the tie."""
    from campfire_pipeline.imaging.align.tie import read_exposure
    return read_exposure(path, snr_min=snr_min, untie=untie)


def read_tie_exposures(paths, snr_min, n_processes, untie=False):
    """``[(path, detections)]`` for the aligned exposures among *paths*; with
    *untie*, at their pre-tie positions (``tie.read_exposure``)."""
    tasks = [(p, float(snr_min), bool(untie)) for p in paths]
    read = dispatch(_tie_read_worker, tasks, n_processes=n_processes,
                    use_starmap=True)
    return [(p, e) for p, e in zip(paths, read) if e is not None]


def require_campfire_engine(cfg, step):
    """The ``jwst`` (Image3Pipeline) outlier and resample engines are retired:
    they worked on full copies of the exposures. A config that still asks for
    one is an error, not a silent switch."""
    implementation = cfg.get('implementation', 'campfire')
    if implementation != 'campfire':
        raise ValueError(
            f"[nircam.{step}].implementation = {implementation!r} is no longer "
            f"supported: the jwst engine was retired. Remove the key (or set "
            f"it to 'campfire').")


def check_resample_inputs(field, config, filtname, expected, status,
                           tiles=None, epoch=None, allow_unhashed=False,
                           allow_mismatch=False):
    """Refuse a standalone resample whose inputs the combine steps before it
    left under another config.

    The full combine phase runs apply_mask, spike_mask, bad_pixel and outlier
    first, each redoing what the current config changed. A standalone
    resample runs none of them, yet writes a mosaic manifest recording the
    current config, so it checks what they left instead:

    * the bad_pixel / outlier flags (:func:`flag_config_state`);
    * the spike mask on the canonical exposure, when the config applies one:
      its ``CFP_SPKE`` hash, or its absence;
    * the spike-mask setting each flag file was made with (``SPKFUSED``):
      the flags would be reset if it were brought to the current one.

    A different config needs ``allow_mismatch``; a stamp with no config hash
    (made before they existed) needs ``allow_unhashed``. Under an override the
    inputs are resampled as they are: nothing is reset.
    """
    from campfire_pipeline.imaging import flags as _flags
    mismatched, unhashed = flag_config_state(field, filtname, expected,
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

    fuse = spike_fuse(field, config)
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
                f"{msg}. Run `cfpipe {cli_name(field)} combine --field "
                f"{field.name}` to redo those steps and resample, or pass "
                f"{option} to resample them as they are.")
    if problems:
        raise ConfigMismatchError("resample: " + " ".join(problems))


def spike_fuse(field, config):
    """True when the spike mask should be applied in the combine."""
    cfg = get_step_config('spike_mask', config, field)
    return bool(cfg.get('enabled', False)) and cfg.get('mode', 'mask') == 'mask'


def _protection_catalog(field, config, outlier_cfg):
    """``(catalog, its hash)`` for the outlier pass's star protection: the
    catalog the field is aligned to (``align/run.py:_resolve_align_refcat``).
    ``(None, None)`` when protection is off or the field's align config names
    no catalog file that exists, and then no star is protected."""
    if not outlier_cfg.get('protect_stars', True):
        return None, None
    from campfire_pipeline.imaging.align.run import _resolve_align_refcat
    from campfire_pipeline.imaging.refcat.io import read_refcat
    try:
        path = _resolve_align_refcat(get_step_config('align', config, field),
                                     field.refcat_dir)
    except (ValueError, FileNotFoundError, KeyError, TypeError):
        log("outlier: the field's align config names no catalog on disk; no "
            "star is protected")
        return None, None
    return read_refcat(path), refcat_hash(path)


def run_outlier(field, config, filtname, n_processes, overwrite, status,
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
    cfg = get_step_config('outlier', config, field)
    require_campfire_engine(cfg, 'outlier')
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
        stars, stars_hash = _protection_catalog(field, config, cfg)
        outlier_block_campfire(
            exposures, every, read_sregions(every), field, cfg,
            processes=n_processes, overwrite=overwrite,
            grid=field.outlier_grid(filtname),
            stars=stars, stars_hash=stars_hash)
        status.load_flags(exposures, field.filter_dir(filtname, work=True))
        return
    visits = group_by_visit(exposures)

    # Pre-filter visits whose members all carry CFP_OUT *AND* whose manifest
    # is unchanged (cheap check); the step itself runs for the rest. The
    # CFP_OUT-only short-circuit avoids the polygon-overlap setup work done at
    # the top of the step on no-op runs.
    from campfire_pipeline.imaging.manifest import (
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
        # the now-absent exposure still pooled (see visit_membership_matches).
        if not visit_membership_matches(manifest, visit, visit_files):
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

    sregions = read_sregions(exposures)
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
    sha = file_sha256(path)
    copy_name = f"{ALIGN_CATALOG_PREFIX}{sha[:12]}_{os.path.basename(path)}"
    dest = os.path.join(field.products_dir, copy_name)
    if not (os.path.exists(dest) and os.path.getsize(dest) == os.path.getsize(path)
            and file_sha256(dest) == sha):
        os.makedirs(field.products_dir, exist_ok=True)
        # one temporary file per writer: combine jobs of two filters of the
        # field can publish the same catalog at once
        tmp = os.path.join(field.products_dir,
                           f'.{copy_name}.{os.getpid()}.tmp')
        shutil.copyfile(path, tmp)
        os.replace(tmp, dest)
    return copy_name


def _catalog_entry(name, path, copy):
    return {'name': name, 'sha256': file_sha256(path) if path else None,
            'copy': copy}


def _aligned_catalog_hashes(exposures):
    """The distinct refcat hashes (``rc=`` of ``CFP_ALGN``) on *exposures*."""
    found = set()
    for path in exposures or ():
        try:
            rc = algn_refcat_hash(cfp.step_value(path, 'CFP_ALGN'))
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
    from campfire_pipeline.imaging.align.borrow import BORROWED_PREFIX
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


def alignment_record(field, config, filtname, exposures=None):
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

    align_cfg = get_step_config('align', config, field)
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
        f"they were aligned to. Run `cfpipe {cli_name(field)} align` to "
        f"re-solve them "
        f"against {solved['name']}.")
    return record(catalogs)


def manifest_provenance(field, config, filtname, flags=None):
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
        'alignment': functools.partial(alignment_record, field, config,
                                       filtname),
        'excluded': {
            'reviewer': sorted(field.excluded_exposures.get(filtname, [])),
            'skip': sorted(field.skip),
        },
        'flags': dict(flags or {}),
    }


def run_resample(field, config, filtname, n_processes, overwrite, status,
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
    cfg = get_step_config('resample', config, field)
    require_campfire_engine(cfg, 'resample')
    resample_step(filtname, exposures, field, cfg, reduction_version,
                  overwrite=overwrite, tiles=tiles, epoch=epoch,
                  n_threads=n_processes,
                  provenance=manifest_provenance(field, config, filtname,
                                                  flags=flags))


def run_apply_mask(field, config, filtname, n_processes, overwrite, status,
                   tiles=None, epoch=None):
    """Write each exposure's user mask (its ``.reg``) to the exposure, where
    the mask changed (``imaging/steps/apply_masks.py``). A field that applies
    its masks in the flag files (``MASKS_IN_FLAGS``) has nothing to do here.
    ``epoch`` restricts to the named epoch's exposures."""
    if getattr(field, 'MASKS_IN_FLAGS', False):
        return          # the field applies its masks in prepare_flags
    exposures = field.get_exposure_files(filtname, tiles=tiles, epoch=epoch)
    if not exposures:
        log(f"apply_mask: no exposures for {filtname}")
        return
    pending = filter_pending_masks(exposures, field, overwrite)
    if not pending:
        return
    from campfire_pipeline.imaging.steps.apply_masks import apply_masks_step
    cfg = get_step_config('apply_mask', config, field)
    pending = detector_sorted(pending)
    log(f"apply_mask: dispatching {len(pending)} exposures for {filtname}")
    dispatch(apply_masks_step, pending, n_processes=n_processes,
             field=field, step_config=cfg, overwrite=overwrite,
             status=status)
    # A changed or removed mask also clears CFP_SPKE on the exposure; re-read
    # the headers so a spike_mask step sees that in this same run.
    status.rescan(pending)


# ---------------------------------------------------------------------------
# The combine phase and the single-step run, for any instrument
# ---------------------------------------------------------------------------

def _prepare_flags(field, config, filt, status, expected, *, overwrite,
                   exclude_not_aligned, tiles, epoch):
    """Bring the flag files the combine's flag steps write up to date (reset
    where the exposure has changed) and load their stamps into the status
    cache. The masks are applied when an exposure is read."""
    field.prepare_flags(filt, status=status, overwrite=overwrite,
                        exclude_not_aligned=exclude_not_aligned,
                        fuse_spike=spike_fuse(field, config),
                        reset=stale_flags(field, filt, expected,
                                          tiles=tiles, epoch=epoch))


def run_combine(field, config, filters=None, n_processes=1, overwrite=False,
                tiles=None, epoch=None, include_unaligned=False,
                allow_unhashed=False, allow_config_mismatch=False):
    """Run the combine steps of *field*'s instrument, in the order of its
    description (``<package>/instrument.py``), across each filter.

    The steps before the first flag step write the exposures (``apply_mask``,
    NIRCam's ``spike_mask``); the flag files are then brought up to date, and
    the flag steps (``outlier``, ``resample``, NIRCam's ``bad_pixel``) read
    the exposures through them and never write an exposure.

    ``tiles`` scopes the *whole* combine phase to exposures overlapping the
    named tile(s): every step sees only the overlapping subset. This is what
    lets a single tile be combined without touching the rest of the field
    (e.g. an A/B reduction), and it pairs with a tile-scoped process phase.
    **Caveat:** restricting the ensemble steps truncates outlier's cross-visit
    median pool and bad_pixel's per-detector stacks, so a tile-scoped mosaic
    may differ at tile boundaries from the same tile built with the whole
    field: a tile-scoped run is a distinct input set by design. ``None`` (the
    default) runs the full field.

    ``epoch`` scopes the whole combine phase to one named epoch's exposure
    subset (fields.toml ``[<field>.<instrument>.epochs.<name>]``) in the same way ``tiles``
    does, and the resulting mosaics carry the epoch name as a trailing filename
    segment. The same ensemble-truncation caveat applies: an epoch mosaic is
    reduced from only the epoch's exposures by design. ``None`` (the default)
    uses the full field with no epoch segment.

    Combine refuses inputs whose process-step config hashes differ from the
    current config (``allow_config_mismatch`` overrides) or that carry none
    (``allow_unhashed``): see :func:`check_combine_config`.
    """
    instrument = instruments.of(field)
    filters = resolve_filters(filters, field)
    reduction_version = resolve_reduction_version(config)
    # Always a real scan here, whatever ``overwrite`` says: the config check
    # reads the exposures' hashes, which combine never rewrites.
    status = scan_status(field, filters)
    expected = activate_config_hashes(config, field)
    # For an align-enabled field, quarantine NOT_ALIGNED exposures from the
    # ensemble (they'd drizzle with a raw WCS). --include-unaligned overrides.
    exclude_not_aligned = (align_enabled(config, field)
                           and not include_unaligned)
    check_combine_config(field, filters, status, expected, tiles=tiles,
                         epoch=epoch, allow_unhashed=allow_unhashed,
                         allow_mismatch=allow_config_mismatch,
                         exclude_not_aligned=exclude_not_aligned)
    if overwrite:
        status = scan_status(field, filters, overwrite=True)
    flags = {'include_unaligned': bool(include_unaligned),
             'allow_unhashed': bool(allow_unhashed),
             'allow_config_mismatch': bool(allow_config_mismatch)}

    log(f"=== Combine phase: field={field.name}, filters={filters}"
        f"{f', epoch={epoch}' if epoch else ''} ===")
    for filt in filters:
        log(f"--- Combine: {filt} ---")
        prepared = False
        for step in instrument.combine:
            if step.flags and not prepared:
                # Nothing after this point writes an exposure.
                _prepare_flags(field, config, filt, status, expected,
                               overwrite=overwrite,
                               exclude_not_aligned=exclude_not_aligned,
                               tiles=tiles, epoch=epoch)
                prepared = True
            run = instrument.runner(step.name)
            if step.name == 'resample':
                run(field, config, filt, n_processes, overwrite, status,
                    reduction_version, tiles=tiles, epoch=epoch, flags=flags)
            else:
                run(field, config, filt, n_processes, overwrite, status,
                    tiles=tiles, epoch=epoch)


def run_step(step_name, field, config, filters=None, n_processes=1,
             overwrite=False, tiles=None, epoch=None, allow_unhashed=False,
             allow_config_mismatch=False):
    """Run one step of *field*'s instrument across the field's filters.

    Used by the per-step commands (``cfpipe <instrument> <step>``). ``align``
    is not a step of either chain: an instrument's own ``run_step`` hands it
    to its align phase before calling this. ``tiles`` restricts the step to
    exposures overlapping the named tile(s); for ``resample`` it additionally
    scopes which mosaics are built. ``epoch`` is only meaningful for
    ``resample``: it subsets the drizzle inputs and labels the mosaics.
    """
    instrument = instruments.of(field)
    try:
        step = instrument.step(step_name)
    except KeyError:
        raise ValueError(
            f"Unknown step '{step_name}'. Known: "
            f"{[s.name for s in instrument.steps]}") from None

    filters = resolve_filters(filters, field)
    status = scan_status(field, filters, overwrite=overwrite)
    log(f"=== Step '{step_name}': field={field.name}, filters={filters} ===")
    expected = activate_config_hashes(config, field)
    check_status = status
    if step_name == 'resample':
        # A standalone resample writes mosaic manifests, so it honours the same
        # config check as the full combine phase.
        check_status = status if not overwrite else scan_status(field, filters)
        check_combine_config(field, filters, check_status, expected,
                             tiles=tiles, epoch=epoch,
                             allow_unhashed=allow_unhashed,
                             allow_mismatch=allow_config_mismatch,
                             exclude_not_aligned=align_enabled(config, field))
    if step.crds:
        from campfire_pipeline.imaging.prefetch import prefetch_process_references
        prefetch_process_references(field, filters, status=status,
                                    overwrite=overwrite)

    # A standalone ensemble step honours the same NOT_ALIGNED quarantine as the
    # full combine phase for align-enabled fields (no --include-unaligned escape
    # hatch on the per-step CLI: the full `combine` command is where you opt in).
    exclude_not_aligned = align_enabled(config, field)
    run = instrument.runner(step_name)

    for filt in filters:
        # A standalone flag step needs the flag files present and current
        # before it runs. ``--overwrite`` resets them only for bad_pixel, the
        # step that writes them first: a forced outlier or resample redoes
        # its own work on top of the earlier steps' flags.
        if step_name == 'resample':
            # A standalone resample runs none of the combine steps before it,
            # so it never resets a flag file (that would drop its outlier
            # stamp and leave the exposure out of the mosaic) and it refuses
            # inputs those steps left under another config.
            check_resample_inputs(field, config, filt, expected, check_status,
                                  tiles=tiles, epoch=epoch,
                                  allow_unhashed=allow_unhashed,
                                  allow_mismatch=allow_config_mismatch)
            field.prepare_flags(filt, status=status,
                                exclude_not_aligned=exclude_not_aligned,
                                fuse_spike=spike_fuse(field, config),
                                keep_spike_setting=True)
        elif step.flags:
            _prepare_flags(field, config, filt, status, expected,
                           overwrite=overwrite and step_name == 'bad_pixel',
                           exclude_not_aligned=exclude_not_aligned,
                           tiles=tiles, epoch=epoch)
        if step_name == 'resample':
            reduction_version = resolve_reduction_version(config)
            run(field, config, filt, n_processes, overwrite, status,
                reduction_version, tiles=tiles, epoch=epoch,
                flags={'allow_unhashed': bool(allow_unhashed),
                       'allow_config_mismatch': bool(allow_config_mismatch)})
        else:
            run(field, config, filt, n_processes, overwrite, status,
                tiles=tiles)
