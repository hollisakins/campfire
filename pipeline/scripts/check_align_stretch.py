#!/usr/bin/env python
"""Check align's limit on a stretched fit against real exposures.

A visit's fit to the catalog may stretch the field by at most
``solve._MAX_STRETCH``; a fit beyond it is discarded (#734). This script asks a
reduced field whether that limit is right. **It changes no exposure**: align's
own code runs with its two write functions replaced by a record, and the size
and time of every file it read are compared at the end.

1. *Audit*: how much every aligned exposure of the filter is stretched on disk,
   from its pre-align WCS (``ALGN_BAK``) and the one it carries, with the visit
   tie taken out, since the limit applies to the fit before it.
2. *Problem visits*: those named with ``--visits`` and every one the audit finds
   beyond the limit are solved twice, without the limit and with it. The report
   also counts the catalog sources there are to match where the visit's *other*
   filters put it, against the number expected by chance: that separates a visit
   with nothing to match from one whose matches were missed. The visit's inputs
   (detections, pre-align WCS, the catalog around it; no pixels) are saved to
   ``visits/<visit>_<filter>.asdf``, small enough for a test: :func:`load_visit`
   and :func:`solve_visit` replay it anywhere.
3. *Healthy visits*: a sample of the others, half of it the visits with the
   fewest matches, is solved twice as well. They must come out identical.

Exposures on the field's skip lists are included: a visit that failed may have
been excluded since. Of ``fields.toml`` only the field's ``align`` table and
``skip`` list are read, from a file of either version, so a tree reduced by an
older pipeline can be checked as it is.

In ``--out``: ``summary.txt``, ``audit.ecsv``, ``replay.ecsv``, and align's own
messages per visit in ``logs/``.

Example
-------
    python pipeline/scripts/check_align_stretch.py --field nep --filter f200w \\
        --visits jw05105014011,jw09263001017 --out ~/scratch/runs/align734 \\
        --processes 8
"""

import os

for _name in ('OMP_NUM_THREADS', 'OPENBLAS_NUM_THREADS', 'MKL_NUM_THREADS'):
    os.environ.setdefault(_name, '1')

import argparse
import contextlib
import dataclasses
import io
import sys
import time
from concurrent.futures import ProcessPoolExecutor, as_completed
from multiprocessing import get_context
from unittest import mock

import numpy as np
from astropy.io import fits
from astropy.table import Table

from campfire_pipeline.imaging.align import apply, solve, tiemap
from campfire_pipeline.imaging.align.tie import _project
from campfire_pipeline.imaging.exposure import model_io

_NO_LIMIT = float('inf')
_MATCH_ARCSEC = 0.3         # a detection beside a catalog source, step 3
_CHANCE_ARCSEC = 10.0       # displaced by this, the matches left are chance


# --- measuring a WCS ---------------------------------------------------------

def compare_sky(before, after):
    """``(stretch, dx, dy)`` between two sets of ``(ra, dec)`` (deg) of the same
    pixel grid: the stretch as align's limit defines it, and the shift of the
    middle of the grid (arcsec; dx along RA)."""
    ok = np.all(np.isfinite([*before, *after]), axis=0)
    if ok.sum() < 3:
        return float('inf'), float('nan'), float('nan')
    ra, dec, ra1, dec1 = (np.asarray(v, float)[ok] for v in (*before, *after))
    middle = len(ra) // 2
    centre = ra[middle], dec[middle]
    p0 = np.transpose(_project(ra, dec, *centre)) / 1e3
    p1 = np.transpose(_project(ra1, dec1, *centre)) / 1e3
    fit, *_ = np.linalg.lstsq(np.column_stack([p0, np.ones(len(p0))]), p1,
                              rcond=None)
    return solve._stretch(fit[:2].T), float(fit[2, 0]), float(fit[2, 1])


def separation_mas(sky, other):
    """Largest distance (mas) between two sets of positions of one grid."""
    d = np.hypot((sky[0] - other[0]) * np.cos(np.radians(sky[1])),
                 sky[1] - other[1]) * 3.6e6
    return float(np.max(d)) if np.all(np.isfinite(d)) else float('inf')


def _grid_sky(wcs, shape):
    ra, dec = wcs(*tiemap._grid(shape))
    return np.asarray(ra, float), np.asarray(dec, float)


def disk_sky(path):
    """``(before, after)`` sky positions of an aligned exposure's pixel grid:
    pre-align, and as the per-visit fit left it (the visit tie taken out)."""
    with fits.open(path, memmap=False) as hdul:
        shape = hdul['SCI'].shape
        tie = tiemap.map_from_header(hdul[0].header)
        before = apply._deserialize_gwcs_from_hdu(hdul[apply.ALGN_BAK_EXTNAME])
    with model_io(path)[0](path) as model:
        after = _grid_sky(model.meta.wcs, shape)
    if tie is not None:
        after = tiemap.invert_on_sky(*after, tie)
    return _grid_sky(before, shape), after


def measure(path):
    """One row of the audit: an exposure's alignment as it is on disk."""
    with fits.open(path, memmap=False) as hdul:
        header = hdul[0].header
        value = str(header.get('CFP_ALGN', ''))
        has_backup = apply.ALGN_BAK_EXTNAME in hdul
        tied = bool(header.get('ALGNTIED', False))
        try:
            n_matched = int(header.get('ALGNNMAT', 0))
        except ValueError:              # not measured
            n_matched = 0
    name = os.path.basename(path).removesuffix('.fits')
    row = dict(exposure=name, visit=name.split('_')[0], status='not run',
               tied=tied, n_matched=n_matched, stretch=np.nan, dx=np.nan,
               dy=np.nan, refcat=apply._algn_rc(value) or '', cfp_algn=value)
    if value == apply.NOT_ALIGNED_SENTINEL:
        row['status'] = 'NOT_ALIGNED'
    elif value and has_backup:
        row['status'] = 'aligned'
        try:
            row['stretch'], row['dx'], row['dy'] = compare_sky(*disk_sky(path))
        except Exception as e:  # noqa: BLE001 — one unreadable WCS, not the audit
            row['status'] = f'unreadable ({type(e).__name__})'
    return row


# --- solving a visit without writing -----------------------------------------

@dataclasses.dataclass
class Visit:
    """Everything align needs to solve one visit in one filter."""

    key: str
    pools: list         # [(pool key, [ExposureMember, ...]), ...]
    detectors: dict     # {pool key: [DetectorInput, ...] or the exception}
    shapes: dict        # {path: (ny, nx)}
    refcat: Table
    config: dict        # the resolved [<instrument>.align] settings


def read_visit(key, pools, refcat, config):
    """The :class:`Visit` align would solve. Detections stored in the exposures
    are reused exactly as align does, else made again from the pixels."""
    detectors, shapes = {}, {}
    for pool, members in pools:
        try:
            detectors[pool] = apply._load_members(members, config)
        except Exception as e:  # noqa: BLE001 — align rejects this one exposure
            detectors[pool] = e
        for m in members:
            with fits.open(m.path, memmap=False) as hdul:
                shapes[m.path] = hdul['SCI'].shape
    return Visit(key, pools, detectors, shapes, refcat, config)


def solve_visit(visit, limit=None):
    """Run ``align_visit_pools`` on *visit* and write nothing.

    *limit* replaces ``solve._MAX_STRETCH`` (``inf`` turns the limit off).
    Returns ``(results, stretches, solutions)``: ``{path: (CFP_ALGN value, WCS or
    None when not aligned)}``, the stretch of every fit made on the way, and
    align's own return value.
    """
    results, stretches = {}, []
    pool_of = {tuple(m.path for m in members): pool
               for pool, members in visit.pools}
    check = solve._check_stretch

    def load(members, config):
        detectors = visit.detectors[pool_of[tuple(m.path for m in members)]]
        if isinstance(detectors, Exception):
            raise detectors
        return [dataclasses.replace(d, catalog=d.catalog.copy())
                for d in detectors]

    def write(path, wcs, value, *args, **kwargs):
        results[path] = (value, wcs)

    def stamp(path, value, *args, **kwargs):
        results[path] = (value, None)

    def checked(matrix):
        stretches.append(solve._stretch(matrix))
        check(matrix)

    with (mock.patch.object(apply, '_load_members', load),
          mock.patch.object(apply, '_write_solution', write),
          mock.patch.object(apply, '_stamp_algn', stamp),
          mock.patch.object(apply, 'model_io', lambda path: (None, None)),
          mock.patch.object(solve, '_check_stretch', checked),
          mock.patch.object(solve, '_MAX_STRETCH',
                            solve._MAX_STRETCH if limit is None else limit)):
        solutions = apply.align_visit_pools(
            visit.pools, visit.refcat, key=visit.key, overwrite=True,
            config={**visit.config, '_reduction_version': 'check'})
    return results, stretches, solutions


@contextlib.contextmanager
def _captured(messages):
    """align's messages (stdout) and tweakwcs's warnings (stderr) in *messages*."""
    with (contextlib.redirect_stdout(messages),
          contextlib.redirect_stderr(messages)):
        yield


def _same_solution(visit, results, other):
    """Do two solves of *visit* agree, to a microarcsecond? Compared by file
    name, since a loaded visit has no directories."""
    other = {os.path.basename(p): wcs for p, (_, wcs) in other.items()}
    if other.keys() != {os.path.basename(p) for p in results}:
        return False
    for path, (_, wcs) in results.items():
        again, shape = other[os.path.basename(path)], visit.shapes[path]
        if (wcs is None) != (again is None):
            return False
        if wcs is not None and separation_mas(
                _grid_sky(wcs, shape), _grid_sky(again, shape)) > 1e-3:
            return False
    return True


def _summary(visit, results, stretches, solutions):
    """The numbers one solve of a visit is judged by."""
    before = {m.path: d.wcs for pool, members in visit.pools
              if not isinstance(visit.detectors[pool], Exception)
              for m, d in zip(members, visit.detectors[pool])}
    sky = {p: _grid_sky(wcs, visit.shapes[p])
           for p, (_, wcs) in results.items() if wcs is not None}
    stretch = [compare_sky(_grid_sky(before[p], visit.shapes[p]), s)[0]
               for p, s in sky.items()]
    return dict(
        sky=sky, n_aligned=len(sky),
        n_matched=sum(s.n_matched for s in solutions if s.status == 'SOLVED'),
        stretch=max(stretch, default=float('nan')),
        largest_fit=max(stretches, default=float('nan')))


def replay_visit(key, pools, refcat, config, log_path=None):
    """One row of the replay: a visit solved without the limit and with it."""
    started, messages = time.time(), io.StringIO()
    try:
        with _captured(messages):
            visit = read_visit(key, pools, refcat, config)
            print('=== without the limit')
            old = _summary(visit, *solve_visit(visit, _NO_LIMIT))
            print('=== with the limit')
            new = _summary(visit, *solve_visit(visit))
    finally:
        if log_path:
            with open(log_path, 'w') as f:
                f.write(messages.getvalue())
    both = old['sky'].keys() & new['sky'].keys()
    moved = [separation_mas(old['sky'][p], new['sky'][p]) for p in both]
    # does the replay give what is on disk? (not when the catalog, the settings
    # or the code have changed since)
    from_disk = []
    for path, sky in old['sky'].items():
        with contextlib.suppress(Exception):    # not aligned on disk
            from_disk.append(separation_mas(sky, disk_sky(path)[1]))
    detected = [len(d.catalog) for ds in visit.detectors.values()
                if not isinstance(ds, Exception) for d in ds]
    return dict(
        visit=key, n_exposures=len(visit.shapes), n_detected=sum(detected),
        old_aligned=old['n_aligned'], old_matched=old['n_matched'],
        old_stretch=old['stretch'], old_largest_fit=old['largest_fit'],
        new_aligned=new['n_aligned'], new_matched=new['n_matched'],
        new_stretch=new['stretch'],
        moved_mas=max(moved, default=float('nan')),
        identical=(old['sky'].keys() == new['sky'].keys()
                   and all(m == 0 for m in moved)),
        from_disk_mas=float(np.median(from_disk)) if from_disk else float('nan'),
        seconds=time.time() - started)


# --- why a visit has few matches ---------------------------------------------

def count_matches(ra, dec, refcat, dx, dy):
    """Catalog sources with a detection within :data:`_MATCH_ARCSEC` once the
    detections are shifted by *dx*, *dy* (arcsec): ``(n, by chance)``, the second
    the mean over eight displaced positions."""
    from scipy.spatial import cKDTree

    centre = np.median(ra), np.median(dec)
    detected = np.transpose(_project(ra, dec, *centre)) / 1e3 + [dx, dy]
    ref = np.transpose(_project(np.asarray(refcat['RA'], float),
                                np.asarray(refcat['DEC'], float), *centre)) / 1e3
    reach = np.max(np.hypot(*detected.T)) + 2 * _CHANCE_ARCSEC
    ref = ref[np.hypot(*ref.T) < reach]     # also drops the far side of the sky
    if len(ref) == 0:
        return 0, 0.0

    def count(offset):
        distance, _ = cKDTree(detected + offset).query(ref)
        return int(np.sum(distance < _MATCH_ARCSEC))

    ring = np.arange(8) * np.pi / 4
    chance = [count(_CHANCE_ARCSEC * np.array([np.cos(a), np.sin(a)]))
              for a in ring]
    return count(np.zeros(2)), float(np.mean(chance))


def study_visit(key, pools, refcat, config, other_filters, save_to):
    """What there was to match in one visit, and its inputs saved to *save_to*.
    *other_filters* is ``{filter: [paths]}`` of the same visit. Returns the lines
    to report."""
    with _captured(io.StringIO()):
        visit = read_visit(key, pools, refcat, config)
        results, _, _ = solve_visit(visit)
    loaded = [d for ds in visit.detectors.values()
              if not isinstance(ds, Exception) for d in ds if len(d.catalog)]
    lines = []
    shifts = []
    for name, paths in other_filters.items():
        rows = [r for r in map(measure, paths) if r['status'] == 'aligned'
                and r['stretch'] <= solve._MAX_STRETCH]
        if rows:
            dx, dy = (float(np.median([r[k] for r in rows])) for k in ('dx', 'dy'))
            shifts.append((dx, dy))
            lines.append(f"  {name}: {len(rows)} of {len(paths)} exposures aligned, "
                         f"{sum(r['n_matched'] for r in rows)} matches, shifted by "
                         f"({dx:+.2f}, {dy:+.2f}) arcsec")
    if loaded and shifts:
        sky = [apply._world(d.wcs, d.catalog['x'], d.catalog['y']) for d in loaded]
        ra, dec = (np.concatenate(v) for v in zip(*sky))
        dx, dy = np.median(shifts, axis=0)
        n, chance = count_matches(ra, dec, visit.refcat, dx, dy)
        lines.append(f"  at that shift this filter's {len(ra)} detections have "
                     f"{n} different catalog sources within {_MATCH_ARCSEC} "
                     f"arcsec ({chance:.1f} by chance)")
    elif not shifts:
        lines.append("  no other filter of this visit is aligned: nothing to "
                     "compare with")
    save_visit(dataclasses.replace(visit, refcat=_around(visit)), save_to)
    with _captured(io.StringIO()):
        again, _, _ = solve_visit(load_visit(save_to))
    lines.append(f"  saved {os.path.basename(save_to)} "
                 f"({os.path.getsize(save_to) / 1e3:.0f} kB); read back, it "
                 + ('solves the same' if _same_solution(visit, results, again)
                    else 'DOES NOT solve the same'))
    return lines


# --- a visit in one small file -----------------------------------------------

def _around(visit):
    """The visit's catalog at its epoch, cut to what a solve can reach."""
    pool, members = visit.pools[0]
    refcat = apply._propagate_refcat(visit.refcat, members[0].path, visit.key)
    corners = [np.array(_grid_sky(d.wcs, visit.shapes[m.path]))
               for k, ms in visit.pools
               if not isinstance(visit.detectors[k], Exception)
               for m, d in zip(ms, visit.detectors[k])]
    if not corners:
        return refcat[:0]
    ra, dec = np.concatenate(corners, axis=1)
    centre = np.nanmedian(ra), np.nanmedian(dec)
    reach = np.nanmax(np.hypot(*_project(ra, dec, *centre))) / 1e3 + 60 + (
        60 * float(visit.config.get('ref_border_arcmin', 1.2))
        + float(visit.config.get('coarse_searchrad', 70.0)))
    ref_ra, ref_dec = (np.asarray(refcat[c], float) for c in ('RA', 'DEC'))
    near = (np.abs(ref_dec - centre[1]) < reach / 3600)
    near[near] = np.hypot(*_project(ref_ra[near], ref_dec[near], *centre)) < (
        reach * 1e3)
    # the positions are at the exposure's epoch now: no motion columns
    return Table({c: np.asarray(refcat[c][near], float)
                  for c in ('RA', 'DEC', 'mag') if c in refcat.colnames})


def save_visit(visit, path):
    """Write *visit* to one ASDF file. It holds no pixels and no full paths."""
    import asdf

    pools = []
    for pool, members in visit.pools:
        detectors = visit.detectors[pool]
        if isinstance(detectors, Exception):
            continue
        pools.append({'key': pool, 'exposures': [{
            'file': os.path.basename(m.path), 'filter': m.filter_name,
            'detector': d.detector, 'shape': list(visit.shapes[m.path]),
            'wcs': d.wcs, 'wcsinfo': {k: float(v) for k, v in d.wcsinfo.items()},
            'mag_calibrated': bool(d.catalog.meta.get('mag_calibrated', False)),
            'catalog': {c: np.asarray(d.catalog[c]) for c in d.catalog.colnames},
        } for m, d in zip(members, detectors)]})
    config = {k: v for k, v in visit.config.items()
              if not isinstance(v, dict) and v is not None}
    tree = {'visit': visit.key, 'config': config, 'pools': pools,
            'refcat': {c: np.asarray(visit.refcat[c])
                       for c in visit.refcat.colnames}}
    asdf.AsdfFile(tree).write_to(path, all_array_compression='zlib')


def load_visit(path):
    """The :class:`Visit` in a file :func:`save_visit` wrote, for
    :func:`solve_visit`. Its paths are bare file names."""
    import asdf

    from campfire_pipeline.imaging.association import ExposureMember

    with asdf.open(path, lazy_load=False, memmap=False) as af:
        tree = af.tree
        pools, detectors, shapes = [], {}, {}
        for pool in tree['pools']:
            members, inputs = [], []
            for e in pool['exposures']:
                members.append(ExposureMember(
                    path=e['file'], filter_name=e['filter'],
                    rootname=e['file'].removesuffix('.fits'),
                    detector=e['detector']))
                inputs.append(solve.DetectorInput(
                    detector=e['detector'], wcs=e['wcs'],
                    wcsinfo=dict(e['wcsinfo']),
                    catalog=Table({c: np.array(v) for c, v in e['catalog'].items()},
                                  meta={'mag_calibrated': e['mag_calibrated']})))
                shapes[e['file']] = tuple(e['shape'])
            pools.append((pool['key'], members))
            detectors[pool['key']] = inputs
        refcat = Table({c: np.array(v) for c, v in tree['refcat'].items()})
        return Visit(tree['visit'], pools, detectors, shapes, refcat,
                     {k: (list(v) if isinstance(v, (list, tuple)) else v)
                      for k, v in tree['config'].items()})


# --- the run -----------------------------------------------------------------

def _run(function, tasks, processes):
    """Yield ``(task, result or exception)`` as each finishes."""
    if processes <= 1 or len(tasks) <= 1:
        for task in tasks:
            try:
                yield task, function(*task)
            except Exception as e:  # noqa: BLE001 — reported by the caller
                yield task, e
        return
    method = 'spawn' if sys.platform == 'darwin' else 'forkserver'
    with ProcessPoolExecutor(processes, mp_context=get_context(method)) as pool:
        futures = {pool.submit(function, *task): task for task in tasks}
        for future in as_completed(futures):
            error = future.exception()
            yield futures[future], (future.result() if error is None else error)


def _stat(paths):
    out = {}
    for path in paths:
        s = os.stat(path)
        out[path] = (s.st_size, s.st_mtime_ns)
    return out


def histogram(stretch, limit):
    """Text histogram of the stretches, half a decade per line."""
    edges = np.concatenate([[0], 10.0 ** np.arange(-6, 0.1, 0.5), [np.inf]])
    values = np.nan_to_num(np.asarray(stretch, float), nan=np.inf)
    counts = [int(np.sum((values >= lo) & (values < hi)))
              for lo, hi in zip(edges[:-1], edges[1:])]
    counts[-1] += int(np.sum(np.isinf(values)))
    width = 50 / max(max(counts), 1)
    lines = []
    for lo, hi, n in zip(edges[:-1], edges[1:], counts):
        mark = '   <- limit' if lo <= limit < hi else ''
        label = (f'{lo:8.3%} - {hi:8.3%}' if np.isfinite(hi)
                 else f'{lo:8.3%} or more   ')
        if n or mark:
            lines.append(f'  {label} {n:6d} {"#" * int(np.ceil(n * width))}{mark}')
    return lines


def choose_sample(rows, exclude, n, seed=0):
    """*n* aligned visits other than *exclude*: half those with the fewest
    matches per exposure, half at random from the rest."""
    matches = {}
    for r in rows:
        if r['status'] == 'aligned' and r['visit'] not in exclude:
            matches.setdefault(r['visit'], []).append(r['n_matched'])
    ordered = sorted(matches, key=lambda v: (np.mean(matches[v]), v))
    if n >= len(ordered):
        return ordered
    fewest, rest = ordered[:(n + 1) // 2], ordered[(n + 1) // 2:]
    chosen = np.random.default_rng(seed).choice(len(rest), n - len(fewest),
                                                replace=False)
    return fewest + [rest[i] for i in sorted(chosen)]


def open_field(name, fields_file=None, config_file=None):
    """``(Field, align settings)`` of a NIRCam field as it is on disk.

    ``Field.load`` and ``setup_workspace`` are not used: they refuse a version 1
    ``fields.toml`` and create the directories they miss.
    """
    import toml

    from campfire_layout import Scope, dir_for, reference_dir, roots

    from campfire_pipeline.config import (
        _load_package_defaults, deep_merge, resolve_fields_file,
    )
    from campfire_pipeline.nircam.constants import LW_FILTERS, SW_FILTERS
    from campfire_pipeline.nircam.field import Field

    root = roots()
    table = toml.load(resolve_fields_file(fields_file)).get(name)
    if table is None:
        raise SystemExit(f"field '{name}' is not in fields.toml")
    # version 2 keeps an instrument's keys in its own table, version 1 did not
    table = table.get('nircam', table)
    config_file = config_file or root.campfire_root / 'config' / 'config.toml'
    user = toml.load(config_file) if os.path.exists(config_file) else {}
    settings = deep_merge(
        deep_merge(_load_package_defaults()['nircam']['align'],
                   user.get('nircam', {}).get('align', {})),
        table.get('align', {}))

    products = os.path.join(root.products, 'nircam', name)
    if not os.path.isdir(products):
        raise SystemExit(f'no reduction of {name} in {products}')
    skip = table.get('skip', [])
    field = Field(
        name=name, files=['jw*'], tangent_point=None, tiles={},
        filters=[f for f in sorted(os.listdir(products))
                 if f in SW_FILTERS or f in LW_FILTERS],
        skip=[skip] if isinstance(skip, str) else list(skip))
    field.campfire_root = str(root.campfire_root)
    field.products_dir = products
    field.reference_dir = str(reference_dir('nircam', Scope(field=name)))
    field.refcat_dir = str(dir_for('nircam_astrom_cat', Scope(field=name)))
    field.excluded_exposures = field._load_excluded_exposures()
    return field, settings


def check_field(field, align_cfg, filtname, out, *, visits=(), sample=40,
                processes=1, refcat_path=None):
    """Run the three steps on one filter; *field* and its align settings as
    :func:`open_field` returns them."""
    from campfire_pipeline.imaging.align.run import (
        _resolve_align_refcat, _visit_tasks,
    )
    from campfire_pipeline.imaging.association import (
        build_exposure_groups, split_pools, unsupported_mode_reason,
    )
    from campfire_pipeline.imaging.orchestrate import refcat_hash
    from campfire_pipeline.imaging.refcat.io import read_refcat

    for name in ('logs', 'visits'):
        os.makedirs(os.path.join(out, name), exist_ok=True)
    limit = solve._MAX_STRETCH
    report = open(os.path.join(out, 'summary.txt'), 'w')

    def say(*lines):
        for line in lines:
            print(line, flush=True)
            print(line, file=report, flush=True)

    refcat_path = refcat_path or _resolve_align_refcat(align_cfg, field.refcat_dir)
    refcat, rc = read_refcat(refcat_path), refcat_hash(refcat_path)
    align_cfg = {**align_cfg, '_refcat_hash': rc}

    kept = set(field.get_exposure_files(filtname))
    field.skip, field.excluded_exposures = [], {}
    paths = field.get_exposure_files(filtname)
    if not paths:
        raise SystemExit(f'no {filtname} exposures in {field.filter_dir(filtname)}')
    files = _stat(paths)
    say(f"{field.name} {filtname}: {len(paths)} exposures "
        f"({len(paths) - len(kept)} on the skip lists), catalog "
        f"{os.path.basename(refcat_path)} ({len(refcat)} sources, rc={rc}), "
        f"limit {limit:.2%}")

    # 1. the audit
    started, rows = time.time(), []
    for (path,), row in _run(measure, [(p,) for p in paths], processes):
        if isinstance(row, Exception):
            say(f'  {os.path.basename(path)}: {type(row).__name__}: {row}')
            continue
        rows.append({**row, 'skipped': path not in kept})
    rows.sort(key=lambda r: r['exposure'])
    Table(rows).write(os.path.join(out, 'audit.ecsv'), format='ascii.ecsv',
                      overwrite=True)
    aligned = [r for r in rows if r['status'] == 'aligned']
    beyond = [r for r in aligned if not r['stretch'] <= limit]
    within = sorted((r for r in aligned if r['stretch'] <= limit),
                    key=lambda r: -r['stretch'])
    others = {}
    for r in rows:
        if r['status'] != 'aligned':
            others[r['status']] = others.get(r['status'], 0) + 1
    say('', f"1. On disk: {len(aligned)} aligned exposures of "
        f"{len({r['visit'] for r in aligned})} visits"
        + ''.join(f', {n} {status}' for status, n in sorted(others.items()))
        + f' ({time.time() - started:.0f} s)',
        *histogram([r['stretch'] for r in aligned], limit))
    if within:
        say(f"  largest within the limit: {within[0]['stretch']:.3%} "
            f"({within[0]['exposure']})")
    say(f'  beyond the limit: {len(beyond)} exposures'
        + ''.join(f"\n    {v}: {sum(r['visit'] == v for r in beyond)}"
                  for v in sorted({r['visit'] for r in beyond})))
    stale = sum(r['refcat'] != rc for r in aligned)
    if stale:
        say(f'  {stale} were aligned to another catalog than this one')

    pools = split_pools(build_exposure_groups(field, [filtname]),
                        pool_modules=align_cfg.get('pool_modules', True))
    pools = [p for p in pools if not unsupported_mode_reason(p.members[0].path)]
    tasks = {key: p for key, p in _visit_tasks(pools, pools)[0]}
    replay = []

    def solve_twice(keys):
        started, done = time.time(), []
        todo = [(k, tasks[k], refcat, align_cfg,
                 os.path.join(out, 'logs', k.replace(':', '_') + '.log'))
                for k in keys]
        for task, row in _run(replay_visit, todo, processes):
            if isinstance(row, Exception):
                say(f'  {task[0]}: {type(row).__name__}: {row}')
                continue
            done.append(row)
            replay.append(row)
            # after every visit: a job that runs out of time leaves its results
            Table(sorted(replay, key=lambda r: r['visit'])).write(
                os.path.join(out, 'replay.ecsv'), format='ascii.ecsv',
                overwrite=True)
            print(f"  [{len(done)}/{len(todo)}] {row['visit']} "
                  f"({row['seconds']:.0f} s)", flush=True)
        say(f'  ({time.time() - started:.0f} s)')
        return sorted(done, key=lambda r: r['visit'])

    def describe(r):
        def one(which):
            n = r[f'{which}_aligned']
            return (f"{n} aligned, {r[f'{which}_matched']} matches, stretched "
                    f"{r[f'{which}_stretch']:.3%}" if n else 'NOT_ALIGNED')
        say(f"  {r['visit']}: {r['n_exposures']} exposures, {r['n_detected']} "
            f"detections", f"    without the limit: {one('old')}"
            + (f" ({r['from_disk_mas']:.2f} mas from what is on disk)"
               if np.isfinite(r['from_disk_mas']) else ''),
            f"    with the limit:    {one('new')}")

    # 2. the problem visits
    problem = {*visits, *(r['visit'] for r in beyond)}
    keys = [k for k in tasks if k.split(':')[0] in problem]
    say('', f'2. Problem visits: {len(keys)}')
    missing = set(visits) - {k.split(':')[0] for k in tasks}
    if missing:
        say(f"  not found: {', '.join(sorted(missing))}")
    if keys:
        for r in solve_twice(keys):
            describe(r)
        say('  What there was to match:')
    study = []
    for key in keys:
        siblings = {}
        for other in field.filters:
            mine = [f for f in field.get_exposure_files(other) if other != filtname
                    and os.path.basename(f).startswith(key.split(':')[0] + '_')]
            if mine:
                siblings[other] = mine
                files.update(_stat(mine))
        study.append((key, tasks[key], refcat, align_cfg, siblings, os.path.join(
            out, 'visits', f"{key.replace(':', '_')}_{filtname}.asdf")))
    for task, lines in _run(study_visit, study, processes):
        say(f'  {task[0]}', *('  ' + line for line in (
            lines if not isinstance(lines, Exception)
            else [f'  {type(lines).__name__}: {lines}'])))

    # 3. a sample of the healthy ones
    chosen = set(choose_sample(rows, problem, sample))
    keys = [k for k in tasks if k.split(':')[0] in chosen]
    say('', f'3. Healthy visits: {len(keys)}')
    if keys:
        healthy = solve_twice(keys)
        changed = [r for r in healthy if not r['identical']]
        say(f'  identical with the limit: {len(healthy) - len(changed)} of '
            f'{len(healthy)}')
        for r in changed:
            describe(r)
        if healthy:
            top = max(healthy, key=lambda r: np.nan_to_num(r['old_largest_fit']))
            say(f"  largest stretch of any fit in them: "
                f"{top['old_largest_fit']:.3%} ({top['visit']}, "
                f"{top['old_matched']} matches)")
        same = [r['from_disk_mas'] for r in healthy
                if np.isfinite(r['from_disk_mas'])]
        if same:
            say(f'  against the exposures on disk: median {np.median(same):.2f} '
                f'mas apart, largest {max(same):.2f}')

    now = _stat(files)
    touched = [p for p in files if files[p] != now[p]]
    say('', f'{len(files)} exposure files checked, '
        + ('none changed' if not touched else
           f'{len(touched)} CHANGED while this ran: '
           + ', '.join(os.path.basename(p) for p in touched[:10])))
    report.close()
    return rows, replay


def main(argv=None):
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--field', required=True)
    parser.add_argument('--filter', required=True)
    parser.add_argument('--out', required=True,
                        help='directory for the results, outside the reduction')
    parser.add_argument('--visits', default='',
                        help='problem visits, whatever the audit says of them, '
                             'comma-separated (jwPPPPPOOOVVV)')
    parser.add_argument('--sample', type=int, default=40,
                        help='healthy visits to replay (default 40)')
    parser.add_argument('--processes', type=int, default=1)
    parser.add_argument('--config', help='user config.toml, as for cfpipe')
    parser.add_argument('--fields', help='fields.toml, instead of the one in '
                                         '$CAMPFIRE_ROOT/config')
    parser.add_argument('--refcat', help='catalog file, instead of the one the '
                                         'field names')
    args = parser.parse_args(argv)

    from campfire_layout import roots

    out = os.path.realpath(os.path.expanduser(args.out))
    r = roots()
    for tree in (r.raw, r.products, r.reference):
        if os.path.commonpath([out, os.path.realpath(tree)]) == os.path.realpath(tree):
            parser.error(f'--out is inside the reduction ({tree})')
    field, settings = open_field(args.field, args.fields, args.config)
    check_field(field, settings, args.filter.lower(), out,
                visits=[v.strip() for v in args.visits.split(',') if v.strip()],
                sample=args.sample, processes=args.processes,
                refcat_path=args.refcat and os.path.expanduser(args.refcat))


if __name__ == '__main__':
    main()
