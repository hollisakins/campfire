"""Orchestration of the HST imaging reduction (ACS/WFC and WFC3/IR).

The phases are every imaging instrument's. So far the process phase holds
``calibrate``, where each RAW exposure under ``raw/<instrument>/`` becomes
canonical calibrated files in the field's filter directory, one per detector
(``hst/steps/calibrate.py``), and ``crreject``, which flags cosmic rays by
comparing the exposures of a visit (``hst/steps/crreject.py``), ``persist``
(WFC3/IR), which flags persistence (``hst/steps/persist.py``), ``bkg``,
the shared background chain per detector file (``hst/steps/bkg.py``), and
``trails``, which writes satellite trails as region files beside the
field's masks (``hst/steps/trails.py``), and ``preview``, the shared render
with flagged pixels blanked
(``hst/steps/preview.py``).

``calibrate`` is hashed (``hst/instrument.py``): it stamps a hash of its
config beside its card, and an exposure calibrated under another context is
calibrated again from its RAW file.
"""

import os

from campfire_pipeline.common import cfp
from campfire_pipeline.common.io import log
from campfire_pipeline.config import get_step_config
from campfire_pipeline.hst.instrument import INSTRUMENTS
from campfire_pipeline.imaging import orchestrate as _shared
from campfire_pipeline.imaging.status import StepStatus

dispatch = _shared.dispatch


def steps_of(field):
    """``(process cards, every card, step names)`` of *field*'s instrument."""
    instrument = INSTRUMENTS[field.instrument]
    return instrument.process_cards, instrument.cards, instrument.step_names


def _scan_status(field, filters, overwrite=False):
    """``StepStatus`` over the field's canonical exposures (see
    ``imaging.orchestrate.scan_status`` for the overwrite rule)."""
    if overwrite:
        return StepStatus(keys=cfp.HST.keys)
    paths = []
    for filt in filters:
        paths.extend(field.get_exposure_files(filt))
    log(f"Pre-scanning CFP_* status for {len(paths)} canonical exposures")
    return StepStatus.scan(paths, keys=cfp.HST.keys)


def _raw_roots(field, filt, tiles=None):
    """Root names of the canonical files whose RAW exposure is on disk."""
    return {os.path.basename(c).removesuffix('.fits')
            for raw in field.get_uncal_files(filt)
            for c in field.canonical_paths(raw, filt)}


def _run_calibrate(field, config, filtname, n_processes, overwrite, status,
                   tiles=None):
    raws = field.get_uncal_files(filtname)
    if not raws:
        log(f"calibrate: no RAW files for {filtname} under {field.raw_root}")
        return
    canon = {raw: field.canonical_paths(raw, filtname) for raw in raws}
    pending = [raw for raw in raws if overwrite or not all(
        os.path.exists(c) and status.has(c, 'CFP_CAL') for c in canon[raw])]
    if len(pending) < len(raws):
        log(f"calibrate: {len(raws) - len(pending)}/{len(raws)} exposures "
            f"already have CFP_CAL; skipping those")
    if not pending:
        return
    from campfire_layout import cache_path

    from campfire_pipeline.hst.steps.calibrate import (
        HST_CRDS_SERVER, calibrate_step, prefetch_references)
    cfg = get_step_config('calibrate', config, field)
    prefetch_references(
        pending, crds_context=cfg['crds_context'],
        crds_path=cache_path('crds_hst'),
        crds_server=cfg.get('crds_server', HST_CRDS_SERVER))
    log(f"calibrate: dispatching {len(pending)} files for {filtname}")
    dispatch(calibrate_step, sorted(pending), n_processes=n_processes,
             field=field, step_config=cfg, overwrite=overwrite, status=status,
             reduction_version=_shared.resolve_reduction_version(config))
    done = [c for raw in pending for c in canon[raw]]
    status.add_paths(done)
    status.mark_all([c for c in done if os.path.exists(c)], 'CFP_CAL')


def _ready(field, filtname, status, step):
    """The filter's detector files that the step before *step* has stamped."""
    cards = steps_of(field)[0]
    names = [name for name, _ in cards]
    previous = cards[names.index(step) - 1][1]
    return [f for f in field.get_exposure_files(filtname)
            if status.has(f, previous)]


def visits_of(files):
    """``{visit: [detector files]}``: a rootname is ``ipppssoot``, and its
    first six characters name the visit."""
    visits = {}
    for f in sorted(files):
        visits.setdefault(os.path.basename(f)[:6], []).append(f)
    return visits


def _run_crreject(field, config, filtname, n_processes, overwrite, status,
                  tiles=None):
    exposures = [f for f in field.get_exposure_files(filtname)
                 if status.has(f, 'CFP_CAL')]
    # left under another config: compared with, never rewritten
    hold = set(_shared.held_exposures(field, exposures, status,
                                      overwrite=overwrite))
    tasks, lone = [], 0
    for visit, files in visits_of(exposures).items():
        if not overwrite and all(status.has(f, 'CFP_CR') for f in files
                                 if f not in hold):
            continue
        lone += len({os.path.basename(f).rsplit('_', 1)[0]
                     for f in files}) < 2
        tasks.append(files)
    if not tasks:
        log(f"crreject: nothing to do for {filtname}")
        return
    log(f"crreject: {len(tasks)} visit(s) of {filtname} to do"
        + (f", {lone} of a single exposure (nothing to compare it with)"
           if lone else ""))
    from campfire_pipeline.hst.steps.crreject import crreject_step
    dispatch(crreject_step, tasks, n_processes=n_processes, field=field,
             step_config=get_step_config('crreject', config, field),
             overwrite=overwrite, status=status, hold=hold)
    status.mark_all([f for files in tasks for f in files if f not in hold],
                    'CFP_CR')


def _run_persist(field, config, filtname, n_processes, overwrite, status,
                 tiles=None):
    from campfire_pipeline.common.wfc3_persist import product_path
    from campfire_pipeline.hst.constants import rootname_of
    from campfire_pipeline.hst.steps import persist

    cfg = get_step_config('persist', config, field)
    ready = _ready(field, filtname, status, 'persist')
    # the detector is one whatever the filter: the exposures an earlier one
    # can have left charge in are the field's, in every filter
    everything = [f for filt in field.filters
                  for f in field.get_exposure_files(filt)
                  if status.has(f, 'CFP_CAL')]
    # left under another config: looked at, never rewritten
    hold = set(_shared.held_exposures(field, ready, status,
                                      overwrite=overwrite))
    tasks = []
    for f in ready:
        if f in hold:
            continue
        product = product_path(field.raw_root, rootname_of(f))
        earlier = persist.earlier_exposures(f, everything,
                                            float(cfg['time']))
        if overwrite or not persist.is_current(f, product, earlier):
            tasks.append((f, product, earlier))
    if not tasks:
        log(f"persist: nothing to do for {filtname}")
        return
    log(f"persist: dispatching {len(tasks)} files for {filtname}")
    results = dispatch(persist.persist_task, tasks, n_processes=n_processes,
                       step_config=cfg)
    status.mark_all([t[0] for t in tasks], 'CFP_PERS')
    # flags that changed under a fitted background: bkg and what follows it
    # were made without them, and run again
    stale = [t[0] for t, (_, _, changed) in zip(tasks, results)
             if changed and status.has(t[0], 'CFP_BKG')]
    for f in stale:
        cfp.clear_from(f, 'CFP_BKG', keyset=cfp.HST)
    if stale:
        status.rescan(stale)
        log(f"persist: the flags of {len(stale)} file(s) changed after their "
            f"background was fitted; bkg and the later steps run again")


def _run_bkg(field, config, filtname, n_processes, overwrite, status,
             tiles=None):
    ready = _ready(field, filtname, status, 'bkg')
    pending = [f for f in ready if overwrite or not status.has(f, 'CFP_BKG')]
    if not pending:
        log(f"bkg: nothing to do for {filtname}")
        return
    log(f"bkg: dispatching {len(pending)} files for {filtname}")
    from campfire_pipeline.hst.steps.bkg import bkg_step
    dispatch(bkg_step, pending, n_processes=n_processes, field=field,
             step_config=get_step_config('bkg', config, field),
             overwrite=overwrite, status=status)
    status.mark_all(pending, 'CFP_BKG')


def _run_trails(field, config, filtname, n_processes, overwrite, status,
                tiles=None):
    from campfire_pipeline.hst.steps.trails import trails_step
    from campfire_pipeline.imaging.steps.apply_masks import reg_file_for
    ready = _ready(field, filtname, status, 'trails')
    pending = [f for f in ready if overwrite or not status.has(f, 'CFP_TRL')]
    if not pending:
        log(f"trails: nothing to do for {filtname}")
        return
    log(f"trails: {len(pending)} files for {filtname}, one after another")
    cfg = get_step_config('trails', config, field)
    # in turn: the finder runs on the processes itself, and a worker
    # process cannot start its own
    for f in sorted(pending):
        trails_step(f, reg_file_for(f, field.mask_dir), step_config=cfg,
                    overwrite=overwrite, status=status,
                    processes=n_processes)
    status.mark_all(pending, 'CFP_TRL')


def _run_preview(field, config, filtname, n_processes, overwrite, status,
                 tiles=None):
    from campfire_pipeline.hst.steps.preview import preview_step
    from campfire_pipeline.imaging.steps.preview import preview_paths
    ready = _ready(field, filtname, status, 'preview')
    pending = [f for f in ready if overwrite
               or not status.has(f, 'CFP_PREV')
               or not all(map(os.path.exists, preview_paths(f)))]
    if not pending:
        log(f"preview: nothing to do for {filtname}")
        return
    log(f"preview: dispatching {len(pending)} files for {filtname}")
    dispatch(preview_step, pending, n_processes=n_processes, field=field,
             step_config=get_step_config('preview', config, field),
             overwrite=overwrite, status=status)
    status.mark_all(pending, 'CFP_PREV')


_RUNNERS = {
    'calibrate': _run_calibrate,
    'crreject': _run_crreject,
    'persist': _run_persist,
    'bkg': _run_bkg,
    'trails': _run_trails,
    'preview': _run_preview,
}


def run_process(field, config, filters=None, n_processes=1, overwrite=False,
                tiles=None):
    """Run the process phase across each filter."""
    filters = list(filters) if filters else list(field.filters)
    status = _scan_status(field, filters, overwrite=overwrite)
    log(f"=== {field.instrument} process phase: field={field.name}, "
        f"filters={filters} ===")
    expected = _shared.activate_config_hashes(config, field)
    if not overwrite:
        _shared.reprocess_mismatched(field, filters, status, expected,
                                      source_roots=_raw_roots,
                                      source='RAW files')
    names = [name for name, _ in steps_of(field)[0]]
    stages = [names]
    if 'persist' in names:
        # persist looks back over every filter's exposures (the detector is
        # one): every filter is calibrated before any is flagged, and flagged
        # before its background is fitted
        i = names.index('persist')
        stages = [names[:i], ['persist'], names[i + 1:]]
    for stage in stages:
        for filt in filters:
            log(f"--- Process: {filt} ({' -> '.join(stage)}) ---")
            for step_name in stage:
                _RUNNERS[step_name](field, config, filt, n_processes,
                                    overwrite, status)


def run_align(field, config, filters=None, n_processes=1, overwrite=False,
              status=None):
    """The align phase: each visit of each filter is fitted to the field's
    reference catalog (``hst/steps/align.py``). A visit is solved again when
    one of its files has no solution, or was solved against another catalog.
    """
    from campfire_pipeline.hst.steps import align
    from campfire_pipeline.imaging.align.run import _resolve_align_refcat
    from campfire_pipeline.imaging.refcat.io import read_refcat

    filters = list(filters) if filters else list(field.filters)
    cfg = get_step_config('align', config, field)
    refcat_path = _resolve_align_refcat(cfg, field.refcat_dir)
    rc = _shared.refcat_hash(refcat_path)
    if status is None:
        status = _scan_status(field, filters, overwrite=overwrite)
    log(f"=== Align phase: field={field.name}, filters={filters}, "
        f"catalog={os.path.basename(refcat_path)} ===")
    refcat = None
    for filt in filters:
        # detection needs the cosmic-ray flags and the background removed
        ready = [f for f in field.get_exposure_files(filt)
                 if status.has(f, 'CFP_BKG')]
        tasks = []
        for visit, files in sorted(visits_of(ready).items()):
            values = [cfp.step_value(f, 'CFP_ALGN', keyset=cfp.HST)
                      for f in files]
            current = all(v is not None and v != cfp.NOT_ALIGNED
                          and _shared.algn_refcat_hash(v) == rc
                          for v in values)
            if overwrite or not current:
                tasks.append((f'{visit}:{filt}', files))
        if not tasks:
            log(f"align: nothing to do for {filt}")
            continue
        if refcat is None:
            refcat = read_refcat(refcat_path)
        log(f"align[{filt}]: {len(refcat)} catalog sources (rc={rc}); "
            f"solving {len(tasks)} visit(s)")
        results = dispatch(align.align_visit_task, tasks,
                           n_processes=n_processes, refcat=refcat, config=cfg,
                           refcat_hash=rc)
        for key, state, files in results:
            status.mark_all(files, 'CFP_ALGN')
            if state != 'SOLVED':
                log(f"align: WARNING visit {key} was not aligned; its "
                    f"exposures keep the archive's WCS and are left out of "
                    f"the combine")


run_combine = _shared.run_combine
run_combine_shard = _shared.run_combine_shard


def run_step(step_name, field, config, filters=None, n_processes=1,
             overwrite=False, tiles=None, epoch=None, **checks):
    """Run one named step across the field's filters. ``checks`` are the
    combine config-check overrides a standalone resample takes."""
    names = steps_of(field)[2]
    if step_name not in names:
        raise ValueError(f"Unknown step '{step_name}'. Known: {names}")
    filters = list(filters) if filters else list(field.filters)
    if step_name == 'align':
        return run_align(field, config, filters=filters,
                         n_processes=n_processes, overwrite=overwrite)
    if step_name not in _RUNNERS:
        # the combine steps are every instrument's
        return _shared.run_step(step_name, field, config, filters=filters,
                                n_processes=n_processes, overwrite=overwrite,
                                tiles=tiles, epoch=epoch, **checks)
    status = _scan_status(field, filters, overwrite=overwrite)
    log(f"=== Step '{step_name}': field={field.name}, filters={filters} ===")
    _shared.activate_config_hashes(config, field)
    for filt in filters:
        _RUNNERS[step_name](field, config, filt, n_processes, overwrite,
                            status)
