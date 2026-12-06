"""Orchestration of the Roman WFI imaging reduction.

Three phases, as for NIRCam and MIRI:

* **process** (here): ``ingest -> bkg -> preview``. ``ingest`` turns each
  Level 2 file under ``raw/romanwfi/`` into a canonical per-detector FITS
  file; the other two mutate it in place.
* **align** and **combine**: NIRCam's own (``nircam.orchestrate.run_align`` /
  ``run_combine``), which only need a field and its config and read
  ``[romanwfi.<step>]`` because the config getter follows
  ``field.instrument``. They open a Roman file through the exposure adapter
  (``imaging/exposure.py``). ``spike_mask`` and ``bad_pixel`` are NIRCam's
  and stay off.

A Level 2 file already carries a WCS, tied to Gaia when ``romancal``'s
tweakreg ran, so the align phase is optional: it runs for a field whose
``[<field>.romanwfi.align]`` is enabled and names a catalog, and otherwise the
combine uses the Level 2 WCS as delivered.
"""

import functools
import importlib
import os

from campfire_pipeline.common import cfp
from campfire_pipeline.common.io import log
from campfire_pipeline.common.parallel import dispatch
from campfire_pipeline.config import get_nircam_step_config as get_step_config
from campfire_pipeline.nircam import orchestrate as _nircam
from campfire_pipeline.nircam.status import StepStatus

PROCESS_STEPS = [
    ('ingest',  'CFP_ING'),
    ('bkg',     'CFP_BKG'),
    ('preview', 'CFP_PREV'),
]
COMBINE_STEPS = [
    ('apply_mask', 'CFP_MASK'),
    ('outlier',    'CFP_OUT'),
    ('resample',   None),
]
CFP_STEPS = PROCESS_STEPS + [('align', 'CFP_ALGN')] + COMBINE_STEPS
STEP_NAMES = [name for name, _ in PROCESS_STEPS + COMBINE_STEPS] + ['align']

# step -> (module, worker). ``preview`` is NIRCam's.
_PER_EXPOSURE = {
    'bkg':     ('campfire_pipeline.roman.steps.bkg', 'bkg_step'),
    'preview': ('campfire_pipeline.nircam.steps.preview', 'preview_step'),
}
_CFP_KEY = dict(PROCESS_STEPS)


def _scan_status(field, filters, overwrite=False):
    """``StepStatus`` over the field's canonical exposures, on Roman's chain
    (see ``nircam.orchestrate._scan_status`` for the overwrite rule)."""
    if overwrite:
        return StepStatus(keys=cfp.ROMANWFI.keys)
    paths = []
    for filt in filters:
        paths.extend(field.get_exposure_files(filt))
    log(f"Pre-scanning CFP_* status for {len(paths)} canonical exposures")
    return StepStatus.scan(paths, keys=cfp.ROMANWFI.keys)


def _run_ingest(field, config, filtname, n_processes, overwrite, status,
                tiles=None):
    from campfire_pipeline.roman.exposure import canonical_name

    l2_files = field.get_l2_files(filtname)
    if not l2_files:
        log(f"ingest: no Level 2 files for {filtname} under {field.raw_root}")
        return
    canon = {f: os.path.join(field.filter_dir(filtname), canonical_name(f))
             for f in l2_files}
    pending = [f for f in l2_files if overwrite or not (
        os.path.exists(canon[f]) and status.has(canon[f], 'CFP_ING'))]
    if len(pending) < len(l2_files):
        log(f"ingest: {len(l2_files) - len(pending)}/{len(l2_files)} "
            f"canonicals already have CFP_ING; skipping those")
    if not pending:
        return
    from campfire_pipeline.roman.steps.ingest import ingest_step
    cfg = get_step_config('ingest', config, field)
    log(f"ingest: dispatching {len(pending)} files for {filtname}")
    dispatch(ingest_step, sorted(pending), n_processes=n_processes,
             field=field, step_config=cfg, overwrite=overwrite, status=status,
             reduction_version=_nircam._resolve_reduction_version(config))
    done = [canon[f] for f in pending]
    status.add_paths(done)
    status.mark_all([c for c in done if os.path.exists(c)], 'CFP_ING')


def _run_per_exposure(step_name, field, config, filtname, n_processes,
                      overwrite, status, tiles=None):
    exposures = field.get_exposure_files(filtname, tiles=tiles)
    if not exposures:
        log(f"{step_name}: no exposures for {filtname}")
        return
    key = _CFP_KEY[step_name]
    pending, _ = _nircam._filter_pending(step_name, exposures, key, status,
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


_RUNNERS = {
    'ingest':  _run_ingest,
    'bkg':     functools.partial(_run_per_exposure, 'bkg'),
    'preview': functools.partial(_run_per_exposure, 'preview'),
}


def run_process(field, config, filters=None, n_processes=1, overwrite=False,
                tiles=None):
    """Run the process phase across each filter."""
    filters = list(filters) if filters else list(field.filters)
    status = _scan_status(field, filters, overwrite=overwrite)
    log(f"=== Roman WFI process phase: field={field.name}, "
        f"filters={filters} ===")
    for filt in filters:
        log(f"--- Process: {filt} ---")
        for step_name, _ in PROCESS_STEPS:
            _RUNNERS[step_name](field, config, filt, n_processes, overwrite,
                                status, tiles=tiles)


def align_enabled(field, config):
    return bool(get_step_config('align', config, field).get('enabled', False))


def run_align(field, config, filters=None, n_processes=1, overwrite=False,
              **kwargs):
    """NIRCam's align phase on the field's Roman exposures, when
    ``[<field>.romanwfi.align]`` is enabled; otherwise a note that the
    Level 2 WCS is kept."""
    filters = list(filters) if filters else list(field.filters)
    if not align_enabled(field, config):
        log(f"align: not enabled for field '{field.name}' "
            f"([{field.name}.romanwfi.align].enabled); the Level 2 WCS is "
            f"used as delivered")
        return
    _nircam.run_align(field, config, filters=filters, n_processes=n_processes,
                      overwrite=overwrite, **kwargs)


def run_combine(field, config, filters=None, **kwargs):
    """NIRCam's combine phase (apply_mask -> outlier -> resample)."""
    filters = list(filters) if filters else list(field.filters)
    if not align_enabled(field, config):
        log("combine: align is not enabled for this field; mosaics are on "
            "the Level 2 WCS")
    _nircam.run_combine(field, config, filters=filters, **kwargs)


def run_step(step_name, field, config, filters=None, n_processes=1,
             overwrite=False, tiles=None, epoch=None):
    """Run one named step across the field's filters."""
    if step_name not in STEP_NAMES:
        raise ValueError(f"Unknown step '{step_name}'. Known: {STEP_NAMES}")
    filters = list(filters) if filters else list(field.filters)
    if step_name == 'align':
        return run_align(field, config, filters=filters,
                         n_processes=n_processes, overwrite=overwrite)
    if step_name not in _RUNNERS:
        # the combine steps are NIRCam's
        return _nircam.run_step(step_name, field, config, filters=filters,
                                n_processes=n_processes, overwrite=overwrite,
                                tiles=tiles, epoch=epoch)
    status = _scan_status(field, filters, overwrite=overwrite)
    log(f"=== Step '{step_name}': field={field.name}, filters={filters} ===")
    for filt in filters:
        _RUNNERS[step_name](field, config, filt, n_processes, overwrite,
                            status, tiles=tiles)
