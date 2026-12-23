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
    align_enabled, get_step_config, hashed_steps, step_config_hashes,
)

from campfire_pipeline.imaging.align.run import (  # noqa: F401
    align_catalogs,
    _resolve_align_refcat,
    _align_group_worker,
    _align_visit_worker,
    _visit_tasks,
    _warn_not_aligned,
    _pending_pools,
    _run_align,
    _apply_tie_worker,
    tie_state_path,
    _tie_fingerprint,
    _tie_filter,
    run_align,
)
from campfire_pipeline.imaging.orchestrate import (  # noqa: F401
    activate_config_hashes as _activate_config_hashes,
    algn_refcat_hash as _algn_refcat_hash,
    check_combine_config as _check_combine_config,
    cli_name as _cli_name,
    config_state as _config_state,
    ConfigMismatchError,
    detector_sorted as _detector_sorted,
    dispatch,
    file_sha256 as _file_sha256,
    filter_pending as _filter_pending,
    filter_pending_masks as _filter_pending_masks,
    flag_config_state as _flag_config_state,
    held_exposures as _held_exposures,
    read_sregions as _read_sregions,
    read_tie_exposures as _read_tie_exposures,
    refcat_hash as _refcat_hash,
    reprocess_mismatched as _reprocess_mismatched,
    resolve_filters as _resolve_filters,
    resolve_reduction_version as _resolve_reduction_version,
    scan_status as _scan_status,
    stale_flags as _stale_flags,
    _tie_read_worker,
    require_campfire_engine as _require_campfire_engine,
    check_resample_inputs as _check_resample_inputs,
    spike_fuse as _spike_fuse,
    run_outlier as _run_outlier,
    _publish_alignment_catalog,
    _catalog_entry,
    _aligned_catalog_hashes,
    _borrowed_donor,
    alignment_record as _alignment_record,
    manifest_provenance as _manifest_provenance,
    run_resample as _run_resample,
    run_apply_mask,
    run_combine,
    run_step as _run_step,
    uncal_roots as _uncal_roots,
    warn_mixed_calibration as _warn_mixed_calibration,
)
from campfire_pipeline.imaging.status import StepStatus
from campfire_pipeline.nircam.instrument import INSTRUMENT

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


# The step chain is NIRCam's description (nircam/instrument.py); these are the
# lists read off it. Each entry is (step_name, cfp_key_or_None).
PROCESS_STEPS = INSTRUMENT.process_cards
COMBINE_STEPS = INSTRUMENT.combine_cards

ALL_STEPS = PROCESS_STEPS + COMBINE_STEPS
# 'align' is not a PROCESS_STEP: it is a phase of its own after process
# (run_align). It is a valid target for `run_step` / the `align` CLI command,
# so it joins the known step names.
STEP_NAMES = [name for name, _ in ALL_STEPS] + ['align']
# Ordered (step, cfp_key) list with `align` at its place between process and
# combine, for the CLI `status` columns and `reset --from <step>` key lookup.
CFP_STEPS = PROCESS_STEPS + [('align', 'CFP_ALGN')] + COMBINE_STEPS

# Steps that hit CRDS — used by run_step() to decide when to pre-fetch
# reference files before parallel dispatch. striping now runs *after* image2
# (on flat-fielded, flux-calibrated cal-stage data) so it no longer resolves a
# flat itself; wisp still runs in the rate frame and resolves its own flat.
_CRDS_STEPS = INSTRUMENT.crds_steps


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


# ---------------------------------------------------------------------------
# Per-step runners (used by run_process / run_combine / run_step)
# ---------------------------------------------------------------------------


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
    cfg = get_step_config('detector1', config, field)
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
    cfg = get_step_config('jackknife', config, field)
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
    cfg = dict(get_step_config('persistence', config, field))
    # The jackknife step's only input is the _jump.fits sidecar this step
    # deletes. Tell persistence whether jackknife is enabled so it retains
    # sidecars for exposures the correction has not stamped yet (standalone
    # `cfpipe nircam persistence` invocations, interrupted runs).
    jk_cfg = get_step_config('jackknife', config, field)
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
    """
    module_basename, func_name, cfp_key = _PER_EXPOSURE_STEPS[step_name]
    exposures = field.get_exposure_files(filtname, tiles=tiles, epoch=epoch)
    if not exposures:
        log(f"{step_name}: no exposures for {filtname}")
        return
    pending, _ = _filter_pending(step_name, exposures, cfp_key, status,
                                 overwrite)
    if not pending:
        return
    fn = _load_step(module_basename, func_name)
    cfg = get_step_config(step_name, config, field)
    pending = _detector_sorted(pending)
    log(f"{step_name}: dispatching {len(pending)} exposures for {filtname}")
    dispatch(fn, pending, n_processes=n_processes,
             field=field, step_config=cfg, overwrite=overwrite,
             status=status)
    status.mark_all(pending, cfp_key)


def _run_diag_striping(field, config, filtname, n_processes, overwrite, status,
                       tiles=None):
    """Opt-in scattered-light diagonal striping. Disabled unless a field
    sets ``[field.nircam.diag_striping].enabled = true``."""
    cfg = get_step_config('diag_striping', config, field)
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
    """Opt-in pre-JHAT astrometric shift. No-op unless ``[[<field>.nircam.wcs_shift]]``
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
    cfg = dict(get_step_config('wcs_shift', config, field))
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


def _run_spike_mask(field, config, filtname, n_processes, overwrite, status,
                    tiles=None, epoch=None):
    """Opt-in diffraction-spike mask (``[nircam.spike_mask].enabled``).

    An ensemble step: a spike pixel is masked only where exposures at another
    roll angle cover the same sky, so the whole filter is recomputed whenever
    any exposure lacks ``CFP_SPKE``. Writes the canonical's CFSPIKE extension.
    """
    cfg = get_step_config('spike_mask', config, field)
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
    cfg = get_step_config('bad_pixel', config, field)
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
    'spike_mask':  _run_spike_mask,
    'bad_pixel':   _run_bad_pixel,
    # apply_mask, outlier and resample are every instrument's
    # (imaging/orchestrate.py; nircam/instrument.py names them)
}


# ---------------------------------------------------------------------------
# Phase orchestrators
# ---------------------------------------------------------------------------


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
    from campfire_pipeline.imaging.prefetch import prefetch_process_references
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
        wisp_method = get_step_config('wisp', config, field).get(
            'method', 'nmf')
        _prefetch_wisp_templates(field, filters, method=wisp_method)
    for filt in filters:
        log(f"--- Process: {filt} ---")
        for step_name, _ in active_steps:
            _RUNNERS[step_name](field, config, filt, n_processes, overwrite,
                                status, tiles=tiles)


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
    re-aligned exposure counts as changed), the absolute catalog, the tie and
    build settings, and the version of the code that measures positions."""
    from campfire_pipeline.imaging.refcat.extract import POSITIONS_VERSION
    def _stat(p):
        st = os.stat(p)
        return [os.path.basename(p), st.st_size, st.st_mtime_ns]
    token = json.dumps(
        {'exposures': sorted(_stat(p) for p in paths),
         'absolute': absolute_hash,
         'tie': {k: tie_cfg[k] for k in sorted(tie_cfg)},
         'build': {k: build_cfg[k] for k in sorted(build_cfg)},
         'centroid': centroid_arcsec, 'tiles': list(tiles),
         'positions': POSITIONS_VERSION},
        sort_keys=True, default=str)
    return hashlib.sha256(token.encode()).hexdigest()[:16]


def _reference_tiles(field):
    """The tiles the reference catalog is extracted on: the field's fiducial
    set (tiles sharing one tangent point and rotation that span the field),
    else every tile (a field with no grids)."""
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
    from campfire_pipeline.imaging.refcat.extract import extract_from_mosaic
    from campfire_pipeline.imaging.refcat.io import (
        make_meta, read_refcat, write_refcat,
    )

    align_cfg = get_step_config('align', config, field)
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
        _require_campfire_engine(get_step_config(step, config, field), step)
    absolute_path, _ = align_catalogs(align_cfg, field.refcat_dir)
    if not absolute_path or not os.path.exists(absolute_path):
        raise FileNotFoundError(
            f"refcat build: the absolute catalog ([<field>.nircam.align].absolute) "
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
        f"[{field.name}.nircam.align] in fields.toml and run `cfpipe nircam align`:")
    log(f'    reference = "{os.path.basename(out)}"')
    if not keep_scratch:
        shutil.rmtree(scratch_dir, ignore_errors=True)
    return out




def run_step(step_name, field, config, filters=None, n_processes=1,
             overwrite=False, **kwargs):
    """Run a single named step across the field's filters (the per-step
    commands, ``cfpipe nircam <step>``): ``align`` is the align phase, the
    rest are steps of NIRCam's chain (``imaging/orchestrate.py::run_step``)."""
    if step_name not in STEP_NAMES:
        raise ValueError(
            f"Unknown step '{step_name}'. Known: {STEP_NAMES}"
        )
    if step_name == 'align':
        run_align(field, config, filters=_resolve_filters(filters, field),
                  n_processes=n_processes, overwrite=overwrite)
        return
    _run_step(step_name, field, config, filters=filters,
              n_processes=n_processes, overwrite=overwrite, **kwargs)
