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
- small readers used by more than one instrument's align and outlier runs.

The step chains and the functions that run them (``run_process``,
``run_combine``, ``run_step``, ``run_align``) are still each instrument's.
"""

import hashlib
import os
import warnings

from astropy.io import fits

from campfire_pipeline.common import cfp
from campfire_pipeline.common.io import log
from campfire_pipeline.common.parallel import dispatch as _dispatch
from campfire_pipeline.config import hashed_steps, step_config_hashes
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
