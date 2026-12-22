"""
The align phase of a JWST imaging field (``cfpipe <instrument> align``).

After process and before combine: each visit's exposures are fitted to the
field's reference catalog (:func:`_run_align`, ``apply.py``), and the visits
are then tied to one another (:func:`_tie_filter`, ``tie.py``). NIRCam and
MIRI run it; MIRI one filter at a time with that filter's settings
(``miri/orchestrate.py``). Roman's align phase is its own
(``roman/align.py``).
"""

import hashlib
import json
import os
from types import SimpleNamespace

import numpy as np

from campfire_pipeline.common import cfp
from campfire_pipeline.common.io import log
from campfire_pipeline.config import align_enabled, get_step_config
from campfire_pipeline.imaging.orchestrate import (
    algn_refcat_hash as _algn_refcat_hash,
    dispatch,
    read_tie_exposures as _read_tie_exposures,
    refcat_hash as _refcat_hash,
    resolve_filters as _resolve_filters,
    resolve_reduction_version as _resolve_reduction_version,
    scan_status as _scan_status,
)


def align_catalogs(align_cfg, refcat_dir):
    """``(absolute, reference)`` paths of a field's two astrometric catalogs.

    ``[<field>.<instrument>.align].absolute`` (``refcat`` is the older name of the same
    key) is the external catalog that places the field on the sky.
    ``[<field>.<instrument>.align].reference`` is optional: a denser catalog in the same
    frame, normally built from the field's own data by
    ``cfpipe nircam refcat build``; ``None`` when the config names none.
    Both are file names in the field's astrometric-catalog directory.
    """
    absolute = align_cfg.get('absolute') or align_cfg.get('refcat')
    reference = align_cfg.get('reference')
    if isinstance(reference, dict):
        raise ValueError(
            "[<field>.<instrument>.align.reference] is a table from an older layout. "
            "`reference` is now the file name of the reference catalog "
            '([<field>.<instrument>.align] reference = "<file>"), and the settings of '
            "`cfpipe nircam refcat build` live in [nircam.align.build].")
    if not absolute and not reference:
        raise ValueError(
            "align config names no catalog. Set [<field>.<instrument>.align].absolute = "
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


def _align_group_worker(key, members, *, refcat, config, overwrite, status):
    """``dispatch`` worker: align one pool. Module-level for pickling."""
    from campfire_pipeline.imaging.align.apply import align_exposure_group
    return align_exposure_group(members, refcat, key=key, config=config,
                                overwrite=overwrite, status=status)


def _align_visit_worker(key, pools, *, refcat, config, overwrite, status):
    """``dispatch`` worker: align the pools of one visit together. Module-level
    for pickling. Returns one solution per pool."""
    from campfire_pipeline.imaging.align.apply import align_visit_pools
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
    log("To retry: retune [<field>.<instrument>.align] in fields.toml (e.g. widen "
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
    NOT_ALIGNED pools (the user may have retuned ``[<field>.<instrument>.align]``) and pools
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
    align_cfg = get_step_config('align', config, field)
    if not align_enabled(config, field):
        return 0

    from campfire_pipeline.imaging.association import (
        build_exposure_groups, split_pools, unsupported_mode_reason,
    )
    from campfire_pipeline.imaging.refcat.io import read_refcat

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


def _apply_tie_worker(path, wcs_map, refcat_hash, version=None):
    """``dispatch`` worker: apply a visit-tie map to one exposure.

    Returns ``None``, or why the map could not be applied to this exposure: it
    then has its pre-align WCS back and is stamped NOT_ALIGNED, and the others
    go on. A full disk or exhausted memory is not about one exposure and
    raises.
    """
    from campfire_pipeline.imaging.align.apply import (
        apply_tie_map, restore_prealign,
    )
    try:
        apply_tie_map(path, wcs_map, refcat_hash)
    except (OSError, MemoryError):
        raise
    except Exception as e:  # noqa: BLE001 — one bad exposure must not abort the field
        reason = f"{type(e).__name__}: {e}"
        log(f"tie: FAILED on {os.path.basename(path)} — {reason}; restoring "
            f"its pre-align WCS and stamping NOT_ALIGNED.")
        restore_prealign(path, version)
        return reason
    return None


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


def _tie_filter(field, align_cfg, filtname, refcat_path, n_processes,
                force=False, version=None):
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

    An exposure its map cannot be applied to becomes NOT_ALIGNED
    (:func:`_apply_tie_worker`) and is listed at the end. The next run fits it
    again and repeats the tie. *version* is stamped on it.
    """
    from astropy.table import Table

    from campfire_pipeline.imaging.align import tie as _tie
    from campfire_pipeline.imaging.align import tiemap
    from campfire_pipeline.imaging.refcat.io import read_refcat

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
    failed = {}         # unit -> paths its map could not be applied to
    if tasks:
        reasons = dispatch(_apply_tie_worker, tasks, n_processes=n_processes,
                           use_starmap=True, version=version)
        unit_of = {p: _tie.unit_key_of(e, by_module) for p, e in pairs}
        for (path, _, _), reason in zip(tasks, reasons):
            if reason is not None:
                failed.setdefault(unit_of[path], []).append(path)

    # Recorded only now: an interrupted run leaves no record, so the next one
    # ties again from wherever the exposures are. Without a fingerprint when a
    # map could not be applied everywhere: that tie is not finished either.
    units['change_mas'] = [change[str(u)] for u in units['unit']]
    units['applied'] = [str(u) in moved for u in units['unit']]
    units.meta.update(
        fingerprint='' if failed else fingerprint, filter=filtname,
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
    if failed:
        n_of = {u: sum(1 for p, _ in pairs if unit_of[p] == u) for u in failed}
        _warn_not_aligned(field, [
            (SimpleNamespace(key=u, n_members=n_of[u]),
             [SimpleNamespace(path=p) for p in paths])
            for u, paths in failed.items()])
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
    align_cfg = get_step_config('align', config, field)
    if not align_enabled(config, field):
        log(f"align: not enabled for field '{field.name}' "
            f"([<field>.<instrument>.align].enabled); nothing to do")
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
                        force=bool(solved) or overwrite,
                        version=_resolve_reduction_version(config))
