"""Orchestration of the Roman WFI imaging reduction.

Three phases, as for NIRCam and MIRI:

* **process** (here): ``ingest -> bkg -> detect -> preview``. ``ingest``
  turns each Level 2 file under ``raw/romanwfi/`` into a canonical
  per-detector FITS file in the tree every field shares; the others mutate it
  in place. ``bkg`` also detects the sources (``steps/detect.py``), so
  ``detect`` only runs where the detection settings changed.
* **align**: each exposure fitted to the field's catalog (``roman/align.py``).
  The result is kept with the field and applied by its combine; no exposure
  is rewritten.
* **combine**: NIRCam's (``nircam.orchestrate.run_combine``), which only
  needs a field and its config and reads ``[romanwfi.<step>]`` because the
  config getter follows ``field.instrument``. It opens a Roman file through
  the exposure adapter (``imaging/exposure.py``). ``spike_mask`` and
  ``bad_pixel`` are NIRCam's and stay off.

Each hashed step (``roman/instrument.py``: ingest, bkg, outlier)
stamps a hash of its config beside its card. The cards are written with
``cfp.format`` under Roman's key set, so the hash rides along; the process
phase makes an exposure again when a step's config changed, and the combine
checks its inputs (see ``nircam/orchestrate.py``). It also makes one again
when its Level 2 file changed: ingest records the file's ``file_date`` and
size (``L2DATE``, ``L2SIZE``), and a replaced file no longer matches them.

A Level 2 file already carries a WCS, tied to Gaia when ``romancal``'s
tweakreg ran. The align phase checks and corrects it per detector, and is on
unless ``[<field>.romanwfi.align]`` disables it; then the combine uses the
Level 2 WCS as delivered.
"""

import functools
import importlib
import os

from campfire_pipeline.common import cfp
from campfire_pipeline.common.io import log
from campfire_pipeline.config import get_step_config
from campfire_pipeline.imaging import orchestrate as _shared
from campfire_pipeline.roman.instrument import INSTRUMENT
from campfire_pipeline.imaging.status import StepStatus

PROCESS_STEPS = INSTRUMENT.process_cards
COMBINE_STEPS = INSTRUMENT.combine_cards
CFP_STEPS = PROCESS_STEPS + [('align', 'CFP_ALGN')] + COMBINE_STEPS
STEP_NAMES = [name for name, _ in PROCESS_STEPS + COMBINE_STEPS] + ['align']

# step -> (module, worker). ``preview`` is NIRCam's.
_PER_EXPOSURE = {
    'bkg':     ('campfire_pipeline.roman.steps.bkg', 'bkg_step'),
    'preview': ('campfire_pipeline.imaging.steps.preview', 'preview_step'),
}
_CFP_KEY = dict(PROCESS_STEPS)
PROCESS_STEP_ORDER = [name for name, _ in PROCESS_STEPS]

# carries the run's config hashes into the worker processes (common/cfp.py)
dispatch = _shared.dispatch


def _l2_roots(field, filt, tiles=None):
    """Root names of the canonical exposures of *filt* whose Level 2 file is
    on disk (what ``ingest`` can make again)."""
    from campfire_pipeline.roman.exposure import canonical_name
    return {canonical_name(f).removesuffix('.fits')
            for f in field.get_l2_files(filt)}


# Primary cards of a canonical exposure that name its Level 2 file's version
# (``roman/steps/ingest.py``), read by the status scan.
L2_IDENTITY = ('L2FILE', 'L2DATE', 'L2SIZE')
# Primary cards the status scan also reads: the identity of the Level 2 file
# and the fingerprint of the detection settings (``steps/detect.py``).
_STATUS_CARDS = L2_IDENTITY + ('SRCFP',)


def _activate(field, config, filters, status, overwrite=False, tiles=None):
    """Stamp each hashed step's config hash beside its card (the table is
    ``roman/instrument.py``), and queue the exposures made under
    another config, or from another version of their Level 2 file: ``ingest``
    makes them again from their Level 2 files, so ``bkg`` never runs twice on
    the same pixels."""
    expected = _shared.activate_config_hashes(config, field)
    old = [p for filt in filters for p in field.stale_field_exposures(filt)]
    if old:
        log(f"process: {len(old)} canonical exposure(s) under "
            f"{os.path.dirname(field.filter_dir(filters[0]))}/<filter>/ are "
            f"from before exposures were shared and are no longer used "
            f"(they now live in products/romanwfi/exposures/); delete them "
            f"when this run has made the shared ones")
    if not overwrite:
        _reingest_changed(field, filters, status, tiles=tiles)
        _shared.reprocess_mismatched(field, filters, status, expected,
                                      tiles=tiles, source_roots=_l2_roots,
                                      source='Level 2 files')
    return expected


def l2_changed(status, path, row):
    """Whether the canonical exposure *path* was made from another version of
    its Level 2 file than *row* (its ``disk_index`` row): the ``file_date``
    or the size differs. None when it can't be told: the canonical predates
    the identity cards, or the Level 2 file is unreadable."""
    from campfire_pipeline.roman.disk_index import UNREADABLE
    date, size = status.card(path, 'L2DATE'), status.card(path, 'L2SIZE')
    if date is None or size is None or row['exposure_type'] == UNREADABLE:
        return None
    return str(date) != str(row['file_date']) or int(size) != int(row['size'])


def _reingest_changed(field, filters, status, tiles=None):
    """Queue the canonical exposures whose Level 2 file changed since they
    were made (:func:`l2_changed`; MAST reprocessed it and the download
    replaced it): forgotten in the status cache, so ``ingest`` makes them
    again and every later step follows. One whose Level 2 file is no longer
    on disk, or no longer the field's, is left as it is. Returns how many
    were queued."""
    from campfire_pipeline.roman.disk_index import l2_name
    index = field.l2_index()
    n_changed = n_unknown = 0
    for filt in filters:
        # only files ingest will make again: a replaced file that left the
        # field (its footprint moved) must not leave a canonical forgotten,
        # or bkg would run again on its processed pixels
        members = {l2_name(p) for p in field.get_l2_files(filt)}
        for path in field.get_exposure_files(filt, tiles=tiles):
            name = status.card(path, 'L2FILE')
            row = index.get(l2_name(name)) if name else None
            if row is None or row['name'] not in members:
                continue
            changed = l2_changed(status, path, row)
            if changed:
                status.forget(path)
                n_changed += 1
            elif changed is None:
                n_unknown += 1
    if n_changed:
        log(f"process: {n_changed} exposure(s) were made from an older "
            f"version of their Level 2 file; ingesting them again")
    if n_unknown:
        log(f"process: {n_unknown} exposure(s) do not record which version of "
            f"their Level 2 file they were made from (ingested before "
            f"L2DATE/L2SIZE, or the file is unreadable); left as they are "
            f"(--overwrite ingests them again)")
    return n_changed


def _scan_status(field, filters, overwrite=False):
    """``StepStatus`` over the field's canonical exposures, on Roman's chain
    (see ``nircam.orchestrate._scan_status`` for the overwrite rule)."""
    if overwrite:
        return StepStatus(keys=cfp.ROMANWFI.keys, cards=_STATUS_CARDS)
    paths = []
    for filt in filters:
        paths.extend(field.get_exposure_files(filt))
    log(f"Pre-scanning CFP_* status for {len(paths)} canonical exposures")
    return StepStatus.scan(paths, keys=cfp.ROMANWFI.keys, cards=_STATUS_CARDS)


def _run_ingest(field, config, filtname, n_processes, overwrite, status,
                tiles=None):
    field.l2_index(processes=n_processes)
    l2_files = field.get_l2_files(filtname)
    if not l2_files:
        log(f"ingest: no Level 2 files for {filtname} under {field.raw_root}")
        return
    canon = {f: field.exposure_path(f) for f in l2_files}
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
             reduction_version=_shared.resolve_reduction_version(config))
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
    pending, _ = _shared.filter_pending(step_name, exposures, key, status,
                                         overwrite)
    if not pending:
        return
    module, func = _PER_EXPOSURE[step_name]
    fn = getattr(importlib.import_module(module), func)
    cfg = get_step_config(step_name, config, field)
    extra = {}
    if step_name == 'bkg':
        # the sources are detected on the pixels bkg has just made
        extra['detect_config'] = get_step_config('detect', config, field)
    log(f"{step_name}: dispatching {len(pending)} exposures for {filtname}")
    dispatch(fn, sorted(pending), n_processes=n_processes, field=field,
             step_config=cfg, overwrite=overwrite, status=status, **extra)
    status.mark_all(pending, key)
    if step_name == 'bkg':
        from campfire_pipeline.roman.steps import detect as _detect
        fp = _detect.fingerprint(_detect.settings(extra['detect_config'],
                                                  filtname))
        status.mark_all(pending, 'CFP_SRC')
        for path in pending:
            status.set_card(path, _detect.FINGERPRINT_CARD, fp)


def _run_detect(field, config, filtname, n_processes, overwrite, status,
                tiles=None):
    """Detect again where the stored detections are missing or were made
    with other settings (``bkg`` makes them otherwise)."""
    from campfire_pipeline.roman.steps import detect as _detect
    exposures = field.get_exposure_files(filtname, tiles=tiles)
    cfg = get_step_config('detect', config, field)
    fp = _detect.fingerprint(_detect.settings(cfg, filtname))
    pending = [p for p in exposures if status.has(p, 'CFP_BKG') and (
        overwrite or not status.has(p, 'CFP_SRC')
        or status.card(p, _detect.FINGERPRINT_CARD) != fp)]
    if not pending:
        return
    log(f"detect: {len(pending)} exposure(s) of {filtname} have no detections "
        f"made with the current [romanwfi.detect]; detecting")
    dispatch(_detect.detect_step, sorted(pending), n_processes=n_processes,
             field=field, step_config=cfg, overwrite=True, status=status)
    status.mark_all(pending, 'CFP_SRC')
    for path in pending:
        status.set_card(path, _detect.FINGERPRINT_CARD, fp)


_RUNNERS = {
    'ingest':  _run_ingest,
    'bkg':     functools.partial(_run_per_exposure, 'bkg'),
    'detect':  _run_detect,
    'preview': functools.partial(_run_per_exposure, 'preview'),
}


def _process_plan(field, config, filt, status, overwrite, tiles=None,
                  shard=None):
    """``{Level 2 file: [steps]}``: what each exposure of *filt* still needs
    (``steps/chain.py``). A step runs again when an earlier one does.

    With *shard* ``(k, n)`` only every n-th of the filter's Level 2 files,
    starting at the k-th (``imaging/shard.py``): the n shards share no
    exposure and together hold them all, so n jobs can process a field at
    once."""
    from campfire_pipeline.imaging.steps.preview import preview_paths
    from campfire_pipeline.roman.steps import detect as _detect
    fp = _detect.fingerprint(_detect.settings(
        get_step_config('detect', config, field), filt))
    in_tiles = (set(field.get_exposure_files(filt, tiles=tiles))
                if tiles else None)
    plan = {}
    for i, l2 in enumerate(field.get_l2_files(filt)):
        if shard is not None and i % shard[1] != shard[0] - 1:
            continue
        canon = field.exposure_path(l2)
        exists = os.path.exists(canon)
        if exists and in_tiles is not None and canon not in in_tiles:
            continue
        steps = []
        if overwrite or not exists or not status.has(canon, 'CFP_ING'):
            steps.append('ingest')
        if steps or not status.has(canon, 'CFP_BKG'):
            steps.append('bkg')                  # detects as well
        elif not status.has(canon, 'CFP_SRC') or \
                status.card(canon, _detect.FINGERPRINT_CARD) != fp:
            steps.append('detect')
        if steps or not status.has(canon, 'CFP_PREV') or not all(
                map(os.path.exists, preview_paths(canon))):
            steps.append('preview')
        if steps:
            plan[l2] = steps
    return plan, fp


def run_process(field, config, filters=None, n_processes=1, overwrite=False,
                tiles=None, shard=None):
    """Run the process phase across each filter: each exposure in one pass,
    read once and written once (``steps/chain.py``). *shard* ``(k, n)`` or
    ``'k/n'`` does one share of the exposures (``imaging/shard.py``)."""
    from campfire_pipeline.imaging.shard import parse_shard
    from collections import Counter

    from campfire_pipeline.roman.steps import detect as _detect
    from campfire_pipeline.roman.steps.chain import process_exposure
    filters = list(filters) if filters else list(field.filters)
    status = _scan_status(field, filters, overwrite=overwrite)
    log(f"=== Roman WFI process phase: field={field.name}, "
        f"filters={filters} ===")
    field.l2_index(processes=n_processes)
    _activate(field, config, filters, status, overwrite=overwrite, tiles=tiles)
    configs = {name: get_step_config(name, config, field)
               for name in ('ingest', 'bkg', 'detect', 'preview')}
    version = _shared.resolve_reduction_version(config)
    for filt in filters:
        log(f"--- Process: {filt} ---")
        shard = parse_shard(shard) if isinstance(shard, str) else shard
        plan, fp = _process_plan(field, config, filt, status, overwrite,
                                 tiles=tiles, shard=shard)
        n_all = len(field.get_l2_files(filt))
        if shard is not None:
            n_all = len(range(shard[0] - 1, n_all, shard[1]))
            log(f"process: shard {shard[0]} of {shard[1]}: {n_all} "
                f"exposure(s)")
        if not plan:
            log(f"process: all {n_all} exposure(s) of {filt} are done")
            continue
        counts = Counter(s for steps in plan.values() for s in steps)
        log(f"process: {len(plan)} of {n_all} exposure(s) of {filt} to do ("
            + ', '.join(f"{s} {counts[s]}" for s in PROCESS_STEP_ORDER
                        if counts[s]) + ")")
        tasks = [(l2, steps) for l2, steps in sorted(plan.items())]
        dispatch(process_exposure, tasks, n_processes=n_processes,
                 use_starmap=True, field=field, configs=configs,
                 reduction_version=version)
        for l2, steps in plan.items():
            canon = field.exposure_path(l2)
            if not os.path.exists(canon):
                continue
            status.add_paths([canon])
            for name in steps:
                status.mark(canon, _CFP_KEY[name])
            if 'bkg' in steps or 'detect' in steps:
                status.mark(canon, 'CFP_SRC')
                status.set_card(canon, _detect.FINGERPRINT_CARD, fp)


def align_enabled(field, config):
    enabled = bool(get_step_config('align', config, field).get('enabled', True))
    # the combine's flag files take the maps whenever align is enabled,
    # also with --include-unaligned (RomanField.prepare_flags)
    field._align_enabled = enabled
    return enabled


def run_align(field, config, filters=None, n_processes=1, overwrite=False,
              **kwargs):
    """The field's align phase (``roman/align.py``), unless
    ``[<field>.romanwfi.align]`` disables it; then a note that the Level 2
    WCS is kept."""
    filters = list(filters) if filters else list(field.filters)
    if not align_enabled(field, config):
        log(f"align: not enabled for field '{field.name}' "
            f"([{field.name}.romanwfi.align].enabled); the Level 2 WCS is "
            f"used as delivered, unchecked")
        return
    from campfire_pipeline.roman import align
    align.run_align(field, config, filters, n_processes=n_processes,
                    overwrite=overwrite)


def default_tiles(field, filtname, tiles):
    """The tiles a combine of *filtname* makes when none are named: for a
    field on a projection region with no tiles of its own, the region's sky
    cells its Level 2 files cover (``plan.cell_coverage``). Otherwise
    *tiles* as given (``None`` is the field's own tiles)."""
    if tiles or not getattr(field, 'region', None) or field.tiles:
        return tiles
    from campfire_pipeline.roman import plan
    cells = list(plan.cell_coverage(field, filtname))
    log(f"combine[{filtname}]: no tiles named; the {len(cells)} sky cell(s) "
        f"of {field.region} with coverage")
    return cells or None


def run_combine(field, config, filters=None, tiles=None, **kwargs):
    """The combine phase (apply_mask -> outlier -> resample). A region
    field's tiles default to its covered sky cells (:func:`default_tiles`)."""
    filters = list(filters) if filters else list(field.filters)
    field._processes = int(kwargs.get('n_processes', 1) or 1)
    if not align_enabled(field, config):
        log("combine: align is not enabled for this field; mosaics are on "
            "the Level 2 WCS, unchecked")
    else:
        from campfire_pipeline.roman import align
        for filt in filters:
            names = None
            if getattr(field, '_job', None) is not None:
                names = {os.path.basename(field.exposure_path(p))
                         for p in field.get_l2_files(filt)}
            align.warn_level2(field, filt, 'combine', names=names)
    try:
        for filt in filters:
            _shared.run_combine(field, config, filters=[filt],
                                tiles=default_tiles(field, filt, tiles),
                                **kwargs)
    finally:
        # the digests kept for this field (RomanField._warm_digests)
        from campfire_pipeline.imaging import manifest
        manifest.use_digest_cache(None)


def run_block(field, config, filtname, name, **kwargs):
    """The combine phase of one block of a region field's cells
    (``roman/plan.py``), safe to run beside other blocks' jobs.

    The block's exposures must be processed and aligned already: a job reads
    exposures and writes only its own flag files, mosaics and manifests. It
    stops when one of the exposures it needs is missing (after a scratch
    purge), because the outlier flags of an exposure depend on every
    exposure near it.
    """
    from campfire_pipeline.roman import plan
    block = plan.find_block(field, config, filtname, name)
    missing = plan.missing_exposures(field, block)
    if missing:
        shown = ', '.join(os.path.basename(p) for p in missing[:5])
        raise RuntimeError(
            f"block {block.name}: {len(missing)} of its {len(block.compared)} "
            f"exposure(s) are not processed ({shown}"
            f"{', ...' if len(missing) > 5 else ''}). Run `cfpipe romanwfi "
            f"process --field {field.name} --filters {filtname}` first.")
    if align_enabled(field, config):
        maps = field.tie_maps(filtname)
        bare = [p for p in block.compared
                if os.path.basename(field.exposure_path(p)) not in maps]
        if bare:
            raise RuntimeError(
                f"block {block.name}: {len(bare)} of its "
                f"{len(block.compared)} exposure(s) are not in the field's "
                f"map table. Run `cfpipe romanwfi align --field "
                f"{field.name} --filters {filtname}` first.")
    view = field.block_view(block)
    # The combine checks the process config of the exposures of its tiles:
    # the block's inputs. The outlier pass also reads what they are compared
    # with, so those are held to the same config here.
    _shared.check_combine_config(
        view, [filtname], _scan_status(view, [filtname]),
        _shared.activate_config_hashes(config, view),
        allow_unhashed=kwargs.get('allow_unhashed', False),
        allow_mismatch=kwargs.get('allow_config_mismatch', False))
    log(f"=== Block {block.name}: {len(block.cells)} cell(s), "
        f"{len(block.inputs)} input(s), {len(block.compared)} exposure(s) "
        f"compared ===")
    run_combine(view, config, filters=[filtname], tiles=list(block.cells),
                **kwargs)


def run_combine_shard(field, config, shard, filters=None, tiles=None,
                      epoch=None, **kwargs):
    """One shard of a combine (``imaging/shard.py``). A region field's work
    units are its blocks of sky cells (``roman/plan.py``), each combined in
    a work directory of its own (:func:`run_block`); a block whose cells
    are all current is skipped. Any other field's are its tiles
    (``imaging/orchestrate.py:run_combine_shard``)."""
    from campfire_pipeline.imaging.shard import take
    filters = list(filters) if filters else list(field.filters)
    if not field.region:
        if kwargs.pop('include_unaligned', False):
            raise ValueError('combine --shard takes no --include-unaligned '
                             'on a field of tiles')
        return _shared.run_combine_shard(
            field, config, shard, filters=filters, tiles=tiles, epoch=epoch,
            step_runner=run_step, **kwargs)
    if tiles or epoch:
        raise ValueError(
            "combine --shard on a region field takes no --tiles or --epoch: "
            "its shards are blocks of the field's sky cells")
    from campfire_pipeline.roman import plan
    for filt in filters:
        blocks = plan.config_blocks(field, config, filt)
        mine = take(blocks, shard)
        current = (set() if kwargs.get('overwrite')
                   else plan.current_cells(field, config, filt))
        todo = [b for b in mine if not set(b.cells) <= current]
        log(f"=== Combine, shard {shard[0]} of {shard[1]}: {filt}, "
            f"{len(mine)} of {len(blocks)} block(s), {len(todo)} to "
            f"combine ===")
        for block in todo:
            run_block(field, config, filt, block.name, **kwargs)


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
        align_enabled(field, config)
        # the combine steps are every instrument's
        for filt in filters:
            _shared.run_step(step_name, field, config, filters=[filt],
                             n_processes=n_processes, overwrite=overwrite,
                             tiles=default_tiles(field, filt, tiles),
                             epoch=epoch, **checks)
        return
    status = _scan_status(field, filters, overwrite=overwrite)
    log(f"=== Step '{step_name}': field={field.name}, filters={filters} ===")
    # a single step stamps its hash; it does not queue reprocessing (that is
    # the process phase's, which runs the whole chain)
    _shared.activate_config_hashes(config, field)
    for filt in filters:
        _RUNNERS[step_name](field, config, filt, n_processes, overwrite,
                            status, tiles=tiles)
