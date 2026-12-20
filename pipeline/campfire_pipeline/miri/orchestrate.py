"""Orchestration of the MIRI imaging reduction.

Three phases, as for NIRCam:

* **process** (here): ``detector1 -> image2 -> edge -> apply_mask -> superbg
  -> bkg -> preview`` on the canonical per-exposure files. ``superbg`` is an
  ensemble step over all of a filter's exposures; the rest are per exposure.
  ``apply_mask`` is NIRCam's (the ``.reg`` of an exposure rasterized into
  ``CFMASK``), run here rather than at combine because ``superbg`` and ``bkg``
  leave masked pixels out of their fits. A ``.reg`` added or edited after
  ``superbg`` ran changes the templates of every exposure in its pools:
  ``apply_mask`` stamps it, and ``superbg`` rebuilds the visits whose pools
  it touches, reading the other exposures back to the frames it first saw
  (``superbg`` and ``bkg`` keep what they did), and ``bkg`` runs again on the
  rebuilt ones. A filter made before they kept it is reprocessed whole from
  its uncal files instead (:func:`_reprocess_stale_masks`). ``superbg`` and
  the combine refuse a filter whose masks are not stamped yet
  (:class:`MaskChangedError`).
* **align** and **combine**: the shared ones (``imaging/align/run.py``,
  ``imaging/orchestrate.py::run_combine``), which only need a field and its
  config. They read ``[miri.<step>]`` because the config getter follows
  ``field.instrument``, and run one filter at a time so that each takes
  settings scaled to its PSF.
"""

import functools
import importlib
import os

from campfire_pipeline.common import cfp
from campfire_pipeline.common.io import log
from campfire_pipeline.config import get_step_config
from campfire_pipeline.imaging import orchestrate as _shared
from campfire_pipeline.imaging.align import run as _align
from campfire_pipeline.miri.instrument import INSTRUMENT
from campfire_pipeline.imaging.status import StepStatus

# carries the run's config hashes into the worker processes (common/cfp.py)
dispatch = _shared.dispatch

# [miri.align] settings that are angles on the sky, and the same in its tie.
_ALIGN_ANGLES = ('match_radius', 'd2d_max', 'max_residual_arcsec', 'tolerance')
_TIE_ANGLES = ('link_radius', 'anchor_radius', 'star_radius', 'sig_detection',
               'sig_floor')


def _psf_factor(filt):
    """``max(1, FWHM / FWHM(F770W))``: what a length sized for a narrow PSF
    is multiplied by for *filt*."""
    from campfire_pipeline.miri.constants import PSF_FWHM_ARCSEC
    fwhm = PSF_FWHM_ARCSEC.get(filt.lower())
    return 1.0 if fwhm is None else max(1.0, fwhm / PSF_FWHM_ARCSEC['f770w'])


def scaled_align_config(cfg, filt):
    """``[miri.align]`` with its matching radii and position errors scaled to
    the filter's PSF (centroid errors grow with the PSF width, and so must the
    radii that decide two positions are one source). Off with
    ``psf_scaling = false``."""
    from campfire_pipeline.imaging.align import tie as _tie
    out = dict(cfg)
    k = _psf_factor(filt)
    if not cfg.get('psf_scaling', True) or k == 1.0:
        return out
    for key in _ALIGN_ANGLES:
        if key in out:
            out[key] = float(out[key]) * k
    tie = {**_tie.DEFAULTS, **(out.get('tie') or {})}
    for key in _TIE_ANGLES:
        tie[key] = float(tie[key]) * k
    out['tie'] = tie
    return out


def filter_align_config(cfg, filt):
    """The align settings one filter runs with: ``[miri.align]`` scaled to its
    PSF (:func:`scaled_align_config`), and its own reference catalog where
    ``[<field>.miri.align.reference_by_filter]`` names one. That catalog
    replaces ``reference`` for this filter only; the others keep the field's.
    """
    out = scaled_align_config(cfg, filt)
    by_filter = {str(k).lower(): v for k, v in
                 (cfg.get('reference_by_filter') or {}).items()}
    if filt.lower() in by_filter:
        out['reference'] = by_filter[filt.lower()]
    return out


def borrow_plan(field, config):
    """``{borrower: donor}`` from ``[<field>.miri.align.borrow]``, checked: a
    donor is one of the field's filters and does not itself borrow."""
    plan = {str(b).lower(): str(d).lower() for b, d in
            (get_step_config('align', config, field).get('borrow')
             or {}).items()}
    known = [f.lower() for f in field.filters]
    for borrower, donor in plan.items():
        if borrower not in known or donor not in known:
            raise ValueError(
                f"[{field.name}.miri.align.borrow] {borrower} = \"{donor}\": "
                f"both must be filters of the field ({known})")
        if donor in plan:
            raise ValueError(
                f"[{field.name}.miri.align.borrow] {borrower} = \"{donor}\": "
                f"{donor} itself borrows (from {plan[donor]}); name a filter "
                f"that is aligned on its own sources")
    return plan


def run_align(field, config, filters=None, n_processes=1, overwrite=False,
              **kwargs):
    """The align phase. Filters that align on their own sources go through
    NIRCam's align, one at a time with settings scaled to their PSF; then each
    filter named in ``[<field>.miri.align.borrow]`` takes its donor's
    per-visit corrections (``imaging/align/borrow.py``). The donor only has to
    be aligned already: it need not be among *filters*."""
    filters = list(filters) if filters else list(field.filters)
    plan = borrow_plan(field, config)
    for filt in [f for f in filters if f.lower() not in plan]:
        _align.run_align(_field_for_filter(field, config, filt), config,
                          filters=[filt], n_processes=n_processes,
                          overwrite=overwrite, **kwargs)
    borrowers = [f for f in filters if f.lower() in plan]
    if not borrowers:
        return
    align_cfg = get_step_config('align', config, field)
    if not align_cfg.get('enabled', False):
        return
    from campfire_pipeline.imaging.align import borrow
    for filt in borrowers:
        donor = plan[filt.lower()]
        log(f"--- Align: {filt} (visit corrections of {donor}) ---")
        borrow.run_borrow(
            field.get_exposure_files(filt), field.get_exposure_files(donor),
            filt, donor,
            outlier_mas=float(align_cfg.get('borrow_outlier_mas', 50.0)),
            n_processes=n_processes, overwrite=overwrite)


# [miri.resample] settings that are lengths (or areas) in mosaic pixels.
_BKGSUB_LINEAR = ('ring_radius_in', 'ring_width', 'ring_clip_box_size',
                  'bg_box_size')
_BKGSUB_LINEAR_LIST = ('tier_kernel_size', 'guard_ceiling_boxes')
_BKGSUB_ODD_LIST = ('tier_dilate_size',)
_BKGSUB_AREA_LIST = ('tier_npixels',)


def scaled_resample_config(cfg, filt):
    """``[miri.resample]`` with its mosaic background-subtraction lengths
    scaled to the filter's PSF.

    The values are NIRCam's, sized for a PSF a few mosaic pixels wide: F560W
    and F770W at 60 mas. A longer filter multiplies lengths by
    ``k = FWHM / FWHM(F770W)`` and areas by ``k**2`` (the trough guard's
    smoothing widths and area with them). Off with
    ``bkgsub_psf_scaling = false``.
    """
    from campfire_pipeline.miri.constants import PSF_FWHM_ARCSEC
    out = dict(cfg)
    fwhm = PSF_FWHM_ARCSEC.get(filt.lower())
    if not cfg.get('bkgsub_psf_scaling', True) or fwhm is None:
        return out
    k = max(1.0, fwhm / PSF_FWHM_ARCSEC['f770w'])
    if k == 1.0:
        return out
    for key in _BKGSUB_LINEAR:
        if key in out:
            out[key] = int(round(out[key] * k))
    for key in _BKGSUB_LINEAR_LIST:
        if key in out:
            out[key] = [max(2, int(round(v * k))) for v in out[key]]
    for key in _BKGSUB_ODD_LIST:
        if key in out:
            out[key] = [int(2 * round((v * k - 1) / 2) + 1) for v in out[key]]
    for key in _BKGSUB_AREA_LIST:
        if key in out:
            out[key] = [max(1, int(round(v * k * k))) for v in out[key]]
    if 'guard_trough_sigmas' in out:
        out['guard_trough_sigmas'] = [v * k for v in out['guard_trough_sigmas']]
    if 'guard_trough_npix' in out:
        out['guard_trough_npix'] = out['guard_trough_npix'] * k * k
    return out


def _field_for_filter(field, config, filt):
    """A copy of *field* whose ``resample`` and ``align`` overrides are the
    filter's scaled tables, so NIRCam's phases (which read one config per
    field) run each MIRI filter with its own."""
    import dataclasses
    overrides = dict(field.step_overrides)
    overrides['resample'] = scaled_resample_config(
        get_step_config('resample', config, field), filt)
    overrides['align'] = filter_align_config(
        get_step_config('align', config, field), filt)
    return dataclasses.replace(field, step_overrides=overrides)


def run_combine(field, config, filters=None, **kwargs):
    """The combine phase, one filter at a time with that filter's
    resample settings. A filter whose user masks changed after ``superbg``
    is refused (:class:`MaskChangedError`): the combine would mask the
    mosaic, but the templates and backgrounds would not know of it."""
    filters = list(filters) if filters else list(field.filters)
    status = _scan_status(field, filters)
    for filt in filters:
        stale = _stale_masks(field, filt, status)
        if stale:
            raise MaskChangedError(_mask_changed_message(filt, stale))
    for filt in filters:
        _shared.run_combine(_field_for_filter(field, config, filt), config,
                            filters=[filt], **kwargs)



def run_combine_shard(field, config, shard, filters=None, step_runner=None,
                      **kwargs):
    """One shard of a combine (``imaging/shard.py``), each filter under its
    own config as :func:`run_combine` runs it."""
    for filt in (list(filters) if filters else list(field.filters)):
        _shared.run_combine_shard(_field_for_filter(field, config, filt),
                                  config, shard, filters=[filt], **kwargs)


PROCESS_STEPS = INSTRUMENT.process_cards
COMBINE_STEPS = INSTRUMENT.combine_cards
CFP_STEPS = PROCESS_STEPS + [('align', 'CFP_ALGN')] + COMBINE_STEPS
STEP_NAMES = [name for name, _ in PROCESS_STEPS + COMBINE_STEPS] + ['align']

# step -> (module, worker). ``preview`` is NIRCam's, unchanged.
_PER_EXPOSURE = {
    'image2':  ('campfire_pipeline.miri.steps.image2', 'image2_step'),
    'edge':    ('campfire_pipeline.miri.steps.edge', 'edge_step'),
    'bkg':     ('campfire_pipeline.miri.steps.bkg', 'bkg_step'),
    'preview': ('campfire_pipeline.imaging.steps.preview', 'preview_step'),
}
_CFP_KEY = dict(PROCESS_STEPS)


def _scan_status(field, filters, overwrite=False):
    """``StepStatus`` over the field's canonical exposures, on MIRI's chain
    (see ``nircam.orchestrate._scan_status`` for the overwrite rule)."""
    if overwrite:
        return StepStatus(keys=cfp.MIRI.keys)
    paths = []
    aux = field.auxiliary_field()
    for filt in filters:
        paths.extend(field.get_exposure_files(filt))
        if aux is not None:
            paths.extend(aux.get_exposure_files(filt))
    log(f"Pre-scanning CFP_* status for {len(paths)} canonical exposures")
    return StepStatus.scan(paths, keys=cfp.MIRI.keys)


def _run_detector1(field, config, filtname, n_processes, overwrite, status,
                   tiles=None):
    uncals = field.get_uncal_files(filtname, tiles=tiles)
    if not uncals:
        log(f"detector1: no uncal files for {filtname}")
        return
    canon = {u: field.get_exposure_path(
        os.path.basename(u).removesuffix('_uncal.fits'), filtname)
        for u in uncals}
    pending = [u for u in uncals if overwrite or not (
        os.path.exists(canon[u]) and status.has(canon[u], 'CFP_DET1'))]
    if len(pending) < len(uncals):
        log(f"detector1: {len(uncals) - len(pending)}/{len(uncals)} canonicals "
            f"already have CFP_DET1; skipping those")
    if not pending:
        return
    from campfire_pipeline.miri.steps.detector1 import detector1_step
    cfg = get_step_config('detector1', config, field)
    log(f"detector1: dispatching {len(pending)} files for {filtname}")
    dispatch(detector1_step, sorted(pending), n_processes=n_processes,
             field=field, step_config=cfg, overwrite=overwrite, status=status,
             reduction_version=_shared.resolve_reduction_version(config))
    done = [canon[u] for u in pending]
    status.add_paths(done)
    status.mark_all([c for c in done if os.path.exists(c)], 'CFP_DET1')


def _run_per_exposure(step_name, field, config, filtname, n_processes,
                      overwrite, status, tiles=None):
    exposures = field.get_exposure_files(filtname, tiles=tiles)
    if not exposures:
        log(f"{step_name}: no exposures for {filtname}")
        return
    key = _CFP_KEY[step_name]
    pending, _ = _shared.filter_pending(step_name, exposures, key, status,
                                         overwrite)
    if not pending:
        return
    module, func = _PER_EXPOSURE[step_name]
    fn = getattr(importlib.import_module(module), func)
    cfg = get_step_config(step_name, config, field)
    log(f"{step_name}: dispatching {len(pending)} exposures for {filtname}")
    dispatch(fn, sorted(pending), n_processes=n_processes, field=field,
             step_config=cfg, overwrite=overwrite, status=status)
    status.mark_all(pending, key)


def _with_auxiliary(runner):
    """Run a per-exposure step on the field, then on its auxiliary exposures
    (all of them: they point elsewhere, so ``tiles`` does not select them)."""
    @functools.wraps(runner)
    def run(field, config, filtname, n_processes, overwrite, status,
            tiles=None):
        runner(field, config, filtname, n_processes, overwrite, status,
               tiles=tiles)
        aux = field.auxiliary_field()
        if aux is not None:
            log(f"auxiliary exposures for {filtname}:")
            runner(aux, config, filtname, n_processes, overwrite, status)
    return run


class MaskChangedError(RuntimeError):
    """A user mask (``.reg``) of a filter changed after ``superbg`` ran on it:
    the filter must be processed again before ``superbg`` or the combine."""


def _mask_groups(field, filtname):
    """``[(field, exposures)]`` of *filtname*: the field's own, then its
    auxiliary exposures (each kind finds its ``.reg`` in its own field's
    ``mask_dir``)."""
    groups = [(field, field.get_exposure_files(filtname))]
    aux = field.auxiliary_field()
    if aux is not None:
        groups.append((aux, aux.get_exposure_files(filtname)))
    return groups


def _stale_masks(field, filtname, status):
    """``[(path, reason)]``: exposures of *filtname* that ``superbg`` has run
    on and whose ``.reg`` no longer matches their ``CFMASK``. An exposure with
    neither a stamp nor a ``.reg`` has no mask to miss."""
    from campfire_pipeline.imaging.steps.apply_masks import (
        mask_staleness, reg_file_for, reg_hash)
    out = []
    for fld, exposures in _mask_groups(field, filtname):
        for f in exposures:
            if not status.has(f, 'CFP_SBKG'):
                continue
            reg = reg_file_for(f, fld.mask_dir)
            stamp = cfp.step_value(f, 'CFP_MASK')
            if stamp is None and reg_hash(reg) is None:
                continue
            reason = mask_staleness(stamp, reg)
            if reason is not None:
                out.append((f, reason))
    return out


def _mask_changed_message(filtname, stale):
    names = ', '.join(os.path.basename(f).removesuffix('.fits')
                      for f, _ in stale[:5])
    more = f' and {len(stale) - 5} more' if len(stale) > 5 else ''
    return (f"{filtname}: the user mask of {len(stale)} exposure(s) changed "
            f"after superbg ran ({names}{more}). Their pools' templates and "
            f"bkg must be rebuilt: run `cfpipe miri process` for this "
            f"filter.")


def _reprocess_stale_masks(field, filters, status):
    """Queue every exposure of a filter with a changed mask for reprocessing,
    unless ``superbg`` can rebuild it in place (``superbg.rebuildable``):
    then ``apply_mask`` stamps the masks and ``superbg`` rebuilds the pools
    they touch.

    The whole filter, own and auxiliary exposures: an exposure's template
    depends on its pool, and ``bkg`` has already run on the frames. As for a
    config change (``imaging.orchestrate.reprocess_mismatched``), each
    exposure is forgotten in the status cache, so detector1 regenerates it
    from its uncal file.

    Raises :class:`MaskChangedError`, before anything is forgotten, when an
    exposure of the filter has no uncal on disk: it cannot be remade, and
    ``apply_mask`` would otherwise restamp its mask over the old pixels.
    """
    for filt in filters:
        stale = _stale_masks(field, filt, status)
        if not stale:
            continue
        if _rebuildable(field, filt):
            log(f"apply_mask: {len(stale)} exposure(s) of {filt} have a mask "
                f"that changed after superbg ran; superbg will rebuild the "
                f"pools they are in")
            continue
        groups = [(exposures, _shared.uncal_roots(fld, filt))
                  for fld, exposures in _mask_groups(field, filt)]
        missing = [f for exposures, roots in groups for f in exposures
                   if os.path.basename(f).removesuffix('.fits') not in roots]
        if missing:
            names = ', '.join(os.path.basename(f).removesuffix('.fits')
                              for f in missing[:5])
            more = f' and {len(missing) - 5} more' if len(missing) > 5 else ''
            raise MaskChangedError(
                _mask_changed_message(filt, stale) + f" {len(missing)} "
                f"exposure(s) of the filter have no uncal file on disk "
                f"({names}{more}): download them, or restore the masks.")
        log(f"apply_mask: {len(stale)} exposure(s) of {filt} have a mask "
            f"that changed after superbg ran; reprocessing the filter from "
            f"its uncal files:")
        for f, reason in stale:
            log(f"  {os.path.basename(f).removesuffix('.fits')}: {reason}")
        for exposures, _ in groups:
            for f in exposures:
                status.forget(f)


def _rebuildable(field, filtname):
    """Whether ``superbg`` can rebuild the filter's pools in place."""
    from campfire_pipeline.miri.steps.superbg import rebuildable
    return all(rebuildable(f) for _, exposures in _mask_groups(field, filtname)
               for f in exposures)


def _run_apply_mask(field, config, filtname, n_processes, overwrite, status,
                    tiles=None):
    """NIRCam's ``apply_mask`` on the exposures whose ``CFMASK`` does not
    match their ``.reg``. A stale one on an exposure past ``superbg`` is
    refused unless ``superbg`` can rebuild its pools in place: in
    ``process``, :func:`_reprocess_stale_masks` has otherwise already queued
    its filter to be remade."""
    exposures = field.get_exposure_files(filtname, tiles=tiles)
    if not exposures:
        return
    # A mask stamped over frames superbg and bkg made, which superbg cannot
    # rebuild, would hide them
    stale = _stale_masks(field, filtname, status)
    if stale and not _rebuildable(field, filtname):
        raise MaskChangedError(_mask_changed_message(filtname, stale))
    pending = _shared.filter_pending_masks(exposures, field, overwrite)
    if not pending:
        return
    from campfire_pipeline.imaging.steps.apply_masks import apply_masks_step
    cfg = get_step_config('apply_mask', config, field)
    log(f"apply_mask: dispatching {len(pending)} exposures for {filtname}")
    dispatch(apply_masks_step, sorted(pending), n_processes=n_processes,
             field=field, step_config=cfg, overwrite=overwrite, status=status)
    status.mark_all(pending, 'CFP_MASK')


def _run_superbg(field, config, filtname, n_processes, overwrite, status,
                 tiles=None):
    """Ensemble over the whole filter. ``tiles`` is ignored: an exposure's
    template depends on the exposures nearest in time, wherever they point.
    The field's auxiliary exposures join the pools and stop here."""
    own = field.get_exposure_files(filtname)
    if not own:
        log(f"superbg: no exposures for {filtname}")
        return
    aux = field.auxiliary_field()
    auxiliary = aux.get_exposure_files(filtname) if aux is not None else []
    exposures = own + auxiliary
    not_ready = [f for f in exposures if not status.has(f, 'CFP_EDGE')]
    if not_ready:
        log(f"superbg: {len(not_ready)}/{len(exposures)} exposures of "
            f"{filtname} have not reached this step; skipping until the whole "
            f"filter has")
        return
    # Exposures left under another config (outside the run's tiles, or with
    # no uncal on disk to remake them from) are donors and are not rewritten:
    # bkg already ran on the frame this step made for them, and a new stamp
    # would hide the mismatch combine refuses them for.
    hold = _shared.held_exposures(field, own, status, overwrite=overwrite)
    if aux is not None:
        hold += _shared.held_exposures(aux, auxiliary, status,
                                        overwrite=overwrite)
    held = set(hold)
    stale = _stale_masks(field, filtname, status)
    if stale:
        raise MaskChangedError(_mask_changed_message(filtname, stale))
    if hold:
        log(f"superbg: {len(hold)} exposure(s) of {filtname} were processed "
            f"under a different config and are left as they are (donors "
            f"only)")
    from campfire_pipeline.miri.steps.superbg import run_superbg
    cfg = get_step_config('superbg', config, field)
    bkg_cfg = get_step_config('bkg', config, field)
    # superbg's masks: [miri.bkg.mask] with the keys of [miri.superbg.mask]
    mask_cfg = dict(bkg_cfg.get('mask', {}), **(cfg.get('mask') or {}))
    written = run_superbg(exposures, field, filtname, cfg, mask_cfg,
                          n_processes=n_processes, auxiliary=auxiliary,
                          bkg_config=bkg_cfg, hold=hold,
                          partial=not overwrite)
    status.mark_all(written, 'CFP_SBKG')
    # those written as they were before bkg: it and the preview run again
    for f in written:
        if not cfp.has_step(f, 'CFP_BKG', keyset=cfp.MIRI):
            status.unmark(f, 'CFP_BKG')
            status.unmark(f, 'CFP_PREV')


_RUNNERS = {
    'detector1': _with_auxiliary(_run_detector1),
    'image2':    _with_auxiliary(
        functools.partial(_run_per_exposure, 'image2')),
    'edge':      _with_auxiliary(
        functools.partial(_run_per_exposure, 'edge')),
    'apply_mask': _with_auxiliary(_run_apply_mask),
    'superbg':   _run_superbg,
    'bkg':       functools.partial(_run_per_exposure, 'bkg'),
    'preview':   functools.partial(_run_per_exposure, 'preview'),
}
_CRDS_STEPS = INSTRUMENT.crds_steps


def run_process(field, config, filters=None, n_processes=1, overwrite=False,
                tiles=None):
    """Run the process phase across each filter."""
    from campfire_pipeline.imaging.prefetch import prefetch_process_references
    filters = list(filters) if filters else list(field.filters)
    status = _scan_status(field, filters, overwrite=overwrite)
    log(f"=== MIRI process phase: field={field.name}, filters={filters} ===")
    # Stamp each hashed step's config hash beside its card (the table is
    # miri/instrument.py), and reprocess what was made under another.
    expected = _shared.activate_config_hashes(config, field)
    if not overwrite:
        _shared.reprocess_mismatched(field, filters, status, expected,
                                      tiles=tiles)
        if field.auxiliary_field() is not None:
            _shared.reprocess_mismatched(field.auxiliary_field(), filters,
                                          status, expected)
    _reprocess_stale_masks(field, filters, status)
    prefetch_process_references(field, filters, status=status,
                                overwrite=overwrite)
    if field.auxiliary_field() is not None:
        prefetch_process_references(field.auxiliary_field(), filters,
                                    status=status, overwrite=overwrite)
    for filt in filters:
        log(f"--- Process: {filt} ---")
        for step_name, _ in PROCESS_STEPS:
            _RUNNERS[step_name](field, config, filt, n_processes, overwrite,
                                status, tiles=tiles)


def run_step(step_name, field, config, filters=None, n_processes=1,
             overwrite=False, tiles=None, epoch=None, **checks):
    """Run one named step across the field's filters. ``checks`` are the
    combine config-check overrides a standalone resample takes
    (``allow_unhashed``, ``allow_config_mismatch``)."""
    if step_name not in STEP_NAMES:
        raise ValueError(f"Unknown step '{step_name}'. Known: {STEP_NAMES}")
    filters = list(filters) if filters else list(field.filters)
    if step_name == 'align':
        return run_align(field, config, filters=filters,
                         n_processes=n_processes, overwrite=overwrite)
    if step_name not in _RUNNERS:
        # the combine steps are every instrument's
        for filt in filters:
            _shared.run_step(step_name, _field_for_filter(field, config, filt),
                             config, filters=[filt], n_processes=n_processes,
                             overwrite=overwrite, tiles=tiles, epoch=epoch,
                             **checks)
        return
    status = _scan_status(field, filters, overwrite=overwrite)
    log(f"=== Step '{step_name}': field={field.name}, filters={filters} ===")
    _shared.activate_config_hashes(config, field)
    if step_name in _CRDS_STEPS:
        from campfire_pipeline.imaging.prefetch import (
            prefetch_process_references)
        prefetch_process_references(field, filters, status=status,
                                    overwrite=overwrite)
        if field.auxiliary_field() is not None:
            prefetch_process_references(field.auxiliary_field(), filters,
                                        status=status, overwrite=overwrite)
    for filt in filters:
        _RUNNERS[step_name](field, config, filt, n_processes, overwrite,
                            status, tiles=tiles)
