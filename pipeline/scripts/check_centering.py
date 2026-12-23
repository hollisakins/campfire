#!/usr/bin/env python
"""Check on a reduced field what the centering rule of #737 changes.

A faint source beside a brighter one used to get the brighter one's position,
in the reference catalog and in the detections of each exposure. This script
runs both with the old centering and the new one, in one checkout. **It changes
nothing in the reduction**: align's own code runs with its two write functions
replaced by a record (``check_align_stretch.py``), and the size and time of
every file it read are compared at the end.

1. *Catalog*: the sources are extracted again from the stacks that
   ``cfpipe nircam refcat build`` kept (``reference_stack/``) and merged as the
   build merges them, once per centering. Written to ``catalogs/old.ecsv`` and
   ``catalogs/new.ecsv``; a later run with the same ``--out`` reuses them.
   ``cutouts.png`` shows sources that moved, on the stack.
2. *Exposures*: a sample of visits, half of it those with the fewest matches,
   is detected with both centerings and solved four times:

   ============  ==============  =================================
   solve         detections      catalog
   ============  ==============  =================================
   ``now``       old centering   the one the field is aligned to
   ``upgraded``  new centering   the one the field is aligned to
   ``old``       old centering   extracted here, old centering
   ``new``       new centering   extracted here, new centering
   ============  ==============  =================================

In ``--out``: ``catalogs/``, ``cutouts.png``, and per filter ``summary.txt``,
``visits.ecsv`` and align's own messages in ``logs/``.

Example
-------
    python pipeline/scripts/check_centering.py --field nep --filter f444w \\
        --out ~/scratch/runs/claude-737 --sample 40 --processes 8
"""

import os
import sys

for _name in ('OMP_NUM_THREADS', 'OPENBLAS_NUM_THREADS', 'MKL_NUM_THREADS'):
    os.environ.setdefault(_name, '1')
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import argparse
import glob
import io
import time
from unittest import mock

import check_align_stretch as stretch
import numpy as np
from astropy.io import fits
from astropy.table import Table
from scipy.spatial import cKDTree

from campfire_pipeline.imaging.align import apply
from campfire_pipeline.imaging.refcat import extract

SOLVES = {'now': ('old', 'in use'), 'upgraded': ('new', 'in use'),
          'old': ('old', 'old'), 'new': ('new', 'new')}
_SHARED_MAS = 1.0           # two rows this close have one position
_MOVED_ARCSEC = 0.05        # a source the rule moved by more than this


def _anywhere(x, y, x_before, y_before, detections, limit=np.inf):
    """Centering before the rule: the second pass only had to stay within
    *limit*, the first was free."""
    if np.isinf(limit):
        return x, y
    ok = (np.isfinite(x) & np.isfinite(y)
          & (np.hypot(x - x_before, y - y_before) < limit))
    return np.where(ok, x, x_before), np.where(ok, y, y_before)


def centering(which):
    """Context in which sources are centered the ``'old'`` or ``'new'`` way."""
    rule = _anywhere if which == 'old' else extract._own_positions
    return mock.patch.object(extract, '_own_positions', rule)


def _unit(ra, dec):
    ra, dec = np.radians(ra), np.radians(dec)
    return np.column_stack([np.cos(dec) * np.cos(ra), np.cos(dec) * np.sin(ra),
                            np.sin(dec)])


def n_sharing(points, radius):
    """How many of *points* have another within *radius*."""
    if len(points) < 2:
        return 0
    return int(np.sum(cKDTree(points).query(points, k=2)[0][:, 1] < radius))


def _sharing_on_sky(table, mas):
    return n_sharing(_unit(table['RA'], table['DEC']), np.radians(mas / 3.6e6))


def _percent(n, total):
    return f'{n} ({100 * n / max(total, 1):.1f}%)'


# --- 1. the catalog ----------------------------------------------------------

def extract_tile(tile, sci, err, settings, centroid_arcsec):
    """``{'old': table, 'new': table}`` of one stack, row for row the same
    sources."""
    mag_range = tuple(settings['mag_range']) if settings['mag_range'] else None
    out = {}
    for which in ('old', 'new'):
        with centering(which):
            out[which], _ = extract.extract_from_mosaic(
                sci, err_path=err, snr_thresh=float(settings['snr_thresh']),
                minarea=int(settings['minarea']),
                snr_min=float(settings['snr_min']), mag_range=mag_range,
                centroid_sigma_arcsec=centroid_arcsec)
    return out


def _moved(old, new):
    """Arcsec between the two positions of each row."""
    return np.hypot((new['RA'] - old['RA']) * np.cos(np.radians(old['DEC'])),
                    new['DEC'] - old['DEC']) * 3600


def cutouts(tiles, stacks, path, n=24, half_arcsec=0.9, seed=0):
    """Stack cutouts of *n* random sources that moved: red cross the old
    position, green circle the new one."""
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    from astropy.wcs import WCS

    rows = [(tile, i) for tile, t in tiles.items()
            for i in np.flatnonzero(_moved(t['old'], t['new']) > _MOVED_ARCSEC)]
    if not rows:
        return 0
    pick = np.random.default_rng(seed).permutation(len(rows))[:n]
    chosen = sorted(rows[i] for i in pick)
    fig, axes = plt.subplots(4, 6, figsize=(15, 10.6))
    for ax in axes.flat:
        ax.set_axis_off()
    for tile in dict.fromkeys(t for t, _ in chosen):
        with fits.open(stacks[tile][0], memmap=True) as hdul:
            hdu = next(h for h in hdul if h.data is not None)
            wcs = WCS(hdu.header)
            scale = extract._pixel_scale_arcsec(wcs)
            half = int(np.ceil(half_arcsec / scale))
            for k, (which, i) in enumerate(chosen):
                if which != tile:
                    continue
                old, new = (wcs.all_world2pix(t['RA'][i], t['DEC'][i], 0)
                            for t in (tiles[tile]['old'], tiles[tile]['new']))
                x, y = (int(round(float(v))) for v in new)
                x0, y0 = max(x - half, 0), max(y - half, 0)
                image = np.array(hdu.data[y0:y + half + 1, x0:x + half + 1], float)
                ax = axes.flat[k]
                top = np.nanpercentile(image, 99.7)
                ax.imshow(np.arcsinh(image / (0.05 * top)), origin='lower',
                          cmap='gray', vmin=-1)
                ax.plot(old[0] - x0, old[1] - y0, 'rx', ms=9, mew=1.6)
                ax.plot(new[0] - x0, new[1] - y0, 'o', ms=11, mew=1.6,
                        mfc='none', mec='lime')
                ax.set_title(f"{tile}  mag {tiles[tile]['new']['mag'][i]:.1f}",
                             fontsize=9)
    fig.suptitle('Sources the rule moved: red cross old, green circle new '
                 f'({2 * half_arcsec:.1f}" boxes)')
    fig.tight_layout()
    fig.savefig(path, dpi=130)
    plt.close(fig)
    return len(rows)


def make_catalogs(field, align_cfg, out, processes, say):
    """Extract and merge both catalogs; ``{'old': table, 'new': table}``."""
    from campfire_pipeline.imaging.align.run import align_catalogs
    from campfire_pipeline.imaging.align.tie import DEFAULTS as TIE
    from campfire_pipeline.imaging.refcat import reference
    from campfire_pipeline.imaging.refcat.io import read_refcat, write_refcat
    from campfire_pipeline.nircam.constants import LW_FILTERS

    paths = {w: os.path.join(out, 'catalogs', f'{w}.ecsv') for w in ('old', 'new')}
    if all(map(os.path.exists, paths.values())):
        say(f"1. Catalog: reusing {os.path.join(out, 'catalogs')}")
        return {w: read_refcat(p) for w, p in paths.items()}

    settings = reference.settings(align_cfg)
    scale = 0.063 if any(f in LW_FILTERS for f in settings['filters']) else 0.031
    centroid = float(align_cfg.get('centroid_sigma') or 0) * scale
    prefix = os.path.join(field.refcat_dir, 'reference_stack',
                          f'{field.name}_reference_stack_')
    stacks = {sci[len(prefix):-len('_sci.fits')]: (sci, sci[:-len('_sci.fits')]
                                                   + '_err.fits')
              for sci in sorted(glob.glob(prefix + '*_sci.fits'))}
    if not stacks:
        raise SystemExit(f'no stack of a catalog build: {prefix}*_sci.fits')
    say(f"1. Catalog: {len(stacks)} stacks of {', '.join(settings['filters'])}, "
        f"window {centroid * 1e3:.0f} mas")
    started, tiles = time.time(), {}
    tasks = [(t, *p, settings, centroid) for t, p in stacks.items()]
    for task, found in stretch._run(extract_tile, tasks, processes):
        if isinstance(found, Exception):
            raise found
        tiles[task[0]] = found
    tiles = {t: tiles[t] for t in stacks}
    for tile, t in tiles.items():
        if len(t['old']) != len(t['new']):
            raise RuntimeError(f"{tile}: {len(t['old'])} rows and {len(t['new'])}")
        moved = _moved(t['old'], t['new'])
        say(f"  {tile}: {len(moved)} rows; one position: "
            f"{_percent(_sharing_on_sky(t['old'], _SHARED_MAS), len(moved))} old, "
            f"{_percent(_sharing_on_sky(t['new'], _SHARED_MAS), len(moved))} new; "
            f"moved: {_percent(np.sum(moved > 0), len(moved))}, by more than "
            f"{_MOVED_ARCSEC * 1e3:.0f} mas: "
            f"{_percent(np.sum(moved > _MOVED_ARCSEC), len(moved))}")

    absolute = read_refcat(align_catalogs(align_cfg, field.refcat_dir)[0])
    tie = {**TIE, **(align_cfg.get('tie') or {})}
    for which, path in paths.items():
        merged, _ = reference.merge_with_absolute(
            reference.merge_tiles([t[which] for t in tiles.values()],
                                  float(settings['tile_radius'])),
            absolute, merge_radius=float(settings['merge_radius']),
            keep_stars=bool(settings['keep_stars']),
            sig_extracted=float(settings['sig_extracted']),
            sig_absolute=float(tie['sig_catalog']))
        write_refcat(merged, path, overwrite=True)
        mosaic = merged[np.asarray(merged['source']).astype(str) == 'mosaic']
        say(f"  {which} catalog: {len(merged)} rows, {len(mosaic)} of them from "
            f"the stacks; within {_SHARED_MAS:.0f} mas of another: "
            f"{_percent(_sharing_on_sky(mosaic, _SHARED_MAS), len(mosaic))}, "
            f"within 100 mas: {_percent(_sharing_on_sky(mosaic, 100), len(mosaic))}")
    try:
        cutouts(tiles, stacks, os.path.join(out, 'cutouts.png'))
    except Exception as e:  # noqa: BLE001 — a picture, not the check
        say(f'  no cutouts: {type(e).__name__}: {e}')
    say(f'  ({time.time() - started:.0f} s)')
    return {w: read_refcat(p) for w, p in paths.items()}


# --- 2. the exposures --------------------------------------------------------

def _separations(solutions):
    """Separations (mas) of the matched sources of a solved visit."""
    out = [np.asarray(d.sep_arcsec, float)[np.asarray(d.matched, bool)]
           for s in solutions if s.status == 'SOLVED' for d in s.detectors
           if d.matched is not None and d.sep_arcsec is not None]
    return np.concatenate(out) * 1e3 if out else np.array([])


def check_visit(key, pools, catalogs, config, log_path):
    """One row: a visit detected both ways and solved as in :data:`SOLVES`."""
    started, messages = time.time(), io.StringIO()
    row, sky = dict(visit=key), {}
    try:
        with (stretch._captured(messages),
              mock.patch.object(apply, '_stored_detections', lambda *a: None)):
            visits = {}
            for which in ('old', 'new'):
                with centering(which):
                    visits[which] = stretch.read_visit(key, pools, None, config)
                cats = [d.catalog for ds in visits[which].detectors.values()
                        if not isinstance(ds, Exception) for d in ds]
                row[f'{which}_detected'] = sum(map(len, cats))
                row[f'{which}_sharing'] = sum(
                    n_sharing(np.column_stack([c['x'], c['y']]), 0.02) for c in cats)
            row['n_exposures'] = len(visits['new'].shapes)
            for name, (detections, catalog) in SOLVES.items():
                print(f'=== {name}: {detections} centering, catalog {catalog}')
                visit = stretch.dataclasses.replace(
                    visits[detections], refcat=catalogs[catalog])
                results, stretches, solutions = stretch.solve_visit(visit)
                got = stretch._summary(visit, results, stretches, solutions)
                sep = _separations(solutions)
                sky[name] = got['sky']
                row.update({f'{name}_aligned': got['n_aligned'],
                            f'{name}_matched': got['n_matched'],
                            f'{name}_sep50': np.median(sep) if len(sep) else np.nan,
                            f'{name}_sep90': (np.percentile(sep, 90)
                                              if len(sep) else np.nan)})
    finally:
        with open(log_path, 'w') as f:
            f.write(messages.getvalue())
    for name, reference in (('upgraded', 'now'), ('old', 'now'), ('new', 'now'),
                            ('new', 'old')):
        both = sky[name].keys() & sky[reference].keys()
        row[f'{name}_from_{reference}'] = max(
            (stretch.separation_mas(sky[name][p], sky[reference][p]) for p in both),
            default=np.nan)
    row['seconds'] = time.time() - started
    return row


def choose_visits(paths, wanted, n):
    """The visits to check, from the exposures' headers."""
    rows = []
    for path in paths:
        header = fits.getheader(path)
        value = str(header.get('CFP_ALGN', ''))
        try:
            matches = int(header.get('ALGNNMAT', 0))
        except (TypeError, ValueError):     # not measured
            matches = 0
        rows.append(dict(visit=os.path.basename(path).split('_')[0],
                         n_matched=matches,
                         status='aligned' if value and
                         value != apply.NOT_ALIGNED_SENTINEL else 'not aligned'))
    return {*wanted, *stretch.choose_sample(rows, set(wanted), n)}


def check_exposures(field, align_cfg, filtname, catalogs, out, wanted, sample,
                    processes, say):
    from campfire_pipeline.imaging.align.run import (
        _resolve_align_refcat, _visit_tasks,
    )
    from campfire_pipeline.imaging.association import (
        build_exposure_groups, split_pools, unsupported_mode_reason,
    )
    from campfire_pipeline.imaging.orchestrate import refcat_hash
    from campfire_pipeline.imaging.refcat.io import read_refcat

    in_use = _resolve_align_refcat(align_cfg, field.refcat_dir)
    catalogs = {**catalogs, 'in use': read_refcat(in_use)}
    config = {**align_cfg, '_refcat_hash': refcat_hash(in_use)}
    paths = field.get_exposure_files(filtname)
    if not paths:
        raise SystemExit(f'no {filtname} exposures in {field.filter_dir(filtname)}')
    files = stretch._stat(paths)
    pools = split_pools(build_exposure_groups(field, [filtname]),
                        pool_modules=align_cfg.get('pool_modules', True))
    pools = [p for p in pools if not unsupported_mode_reason(p.members[0].path)]
    chosen = choose_visits(paths, wanted, sample)
    tasks = [(key, p, catalogs, config,
              os.path.join(out, 'logs', key.replace(':', '_') + '.log'))
             for key, p in _visit_tasks(pools, pools)[0]
             if key.split(':')[0] in chosen]
    say('', f'2. Exposures: {len(tasks)} visits of {filtname}, in use: '
        f"{os.path.basename(in_use)} ({len(catalogs['in use'])} rows)")
    started, rows = time.time(), []
    for task, row in stretch._run(check_visit, tasks, processes):
        if isinstance(row, Exception):
            say(f'  {task[0]}: {type(row).__name__}: {row}')
            continue
        rows.append(row)
        # after every visit: a job that runs out of time leaves its results
        Table(sorted(rows, key=lambda r: r['visit'])).write(
            os.path.join(out, 'visits.ecsv'), format='ascii.ecsv', overwrite=True)
        print(f"  [{len(rows)}/{len(tasks)}] {row['visit']} "
              f"({row['seconds']:.0f} s)", flush=True)
    if rows:
        report(Table(rows), say)
    now = stretch._stat(files)
    touched = [os.path.basename(p) for p in files if files[p] != now[p]]
    say(f'  ({time.time() - started:.0f} s)', '', f'{len(files)} exposure files '
        'checked, ' + (f"{len(touched)} CHANGED while this ran: "
                       + ', '.join(touched[:10]) if touched else 'none changed'))


def report(t, say):
    for which in ('old', 'new'):
        n = int(np.sum(t[f'{which}_detected']))
        say(f'  detections, {which} centering: {n}, one position: '
            f"{_percent(int(np.sum(t[f'{which}_sharing'])), n)}")
    say('', '  solve      exposures aligned   matches   separation of the matches, '
        'mas: 50%   90%   (medians over the visits)')
    for name in SOLVES:
        say(f"  {name:9s} {int(np.sum(t[f'{name}_aligned'])):9d} of "
            f"{int(np.sum(t['n_exposures'])):<6d} "
            f"{int(np.sum(t[f'{name}_matched'])):9d} "
            f"{np.nanmedian(t[f'{name}_sep50']):40.2f} "
            f"{np.nanmedian(t[f'{name}_sep90']):6.2f}")
    say('', '  largest move of any pixel of a visit, mas: median, 90%, largest')
    for name, reference in (('upgraded', 'now'), ('old', 'now'), ('new', 'now'),
                            ('new', 'old')):
        d = np.asarray(t[f'{name}_from_{reference}'], float)
        d = d[np.isfinite(d)]
        if len(d):
            worst = t['visit'][int(np.nanargmax(t[f'{name}_from_{reference}']))]
            say(f'  {name:9s} from {reference:4s} {np.median(d):8.2f} '
                f'{np.percentile(d, 90):8.2f} {d.max():8.2f} ({worst})')
    lost = t[(t['new_aligned'] < t['now_aligned'])
             | (t['upgraded_aligned'] < t['now_aligned'])]
    say('', f'  visits with fewer exposures aligned than now: {len(lost)}'
        + ''.join(f"\n    {r['visit']}: now {r['now_aligned']}, upgraded "
                  f"{r['upgraded_aligned']}, new {r['new_aligned']} of "
                  f"{r['n_exposures']}" for r in lost))


def main(argv=None):
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--field', required=True)
    parser.add_argument('--filter', help='without it, the catalogs only')
    parser.add_argument('--out', required=True,
                        help='directory for the results, outside the reduction')
    parser.add_argument('--visits', default='',
                        help='visits to check whatever the sample, '
                             'comma-separated (jwPPPPPOOOVVV)')
    parser.add_argument('--sample', type=int, default=40,
                        help='visits to check (default 40)')
    parser.add_argument('--processes', type=int, default=1)
    parser.add_argument('--tile-processes', type=int, default=1,
                        help='stacks extracted at once (memory: several times '
                             'the size of a stack each)')
    parser.add_argument('--config', help='user config.toml, as for cfpipe')
    parser.add_argument('--fields', help='fields.toml, instead of the one in '
                                         '$CAMPFIRE_ROOT/config')
    args = parser.parse_args(argv)

    from campfire_layout import roots

    out = os.path.realpath(os.path.expanduser(args.out))
    r = roots()
    for tree in map(os.path.realpath, (r.raw, r.products, r.reference)):
        if os.path.commonpath([out, tree]) == tree:
            parser.error(f'--out is inside the reduction ({tree})')
    field, settings = stretch.open_field(args.field, args.fields, args.config)
    filtname = args.filter and args.filter.lower()
    results = os.path.join(out, filtname or 'catalogs')
    os.makedirs(os.path.join(out, 'catalogs'), exist_ok=True)
    os.makedirs(os.path.join(results, 'logs'), exist_ok=True)
    with open(os.path.join(results, 'summary.txt'), 'w') as report_file:
        def say(*lines):
            for line in lines:
                print(line, flush=True)
                print(line, file=report_file, flush=True)
        catalogs = make_catalogs(field, settings, out, args.tile_processes, say)
        if filtname:
            check_exposures(field, settings, filtname, catalogs, results,
                            [v.strip() for v in args.visits.split(',') if v.strip()],
                            args.sample, args.processes, say)


if __name__ == '__main__':
    main()
