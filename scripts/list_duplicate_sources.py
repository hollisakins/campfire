#!/usr/bin/env python3
"""List deployed NIRSpec targets that the pipeline no longer extracts because
another source has their light. Read-only: it changes no file and no row.

Two catalog sources close together in one MSA shutter give one spectrum, and one
source can be in the catalog under two IDs. ``cfpipe`` extracts one of each
(``MetaFile.duplicate_sources``); observations reduced before that rule still
have both. This script applies the rule to the MSA metafiles in
``$CAMPFIRE_ROOT/products/nirspec/<obs>/`` and looks up what is deployed.

What to check before removing a target:

* ``object goes``: its object has no other target and goes with it. An
  inspected redshift on such an object is lost; it is marked ``INSPECTED``.
* ``along``: how far apart the two sources are along the slit. Beyond 0.2" both
  are extracted, so a larger value is of one source under two IDs.

A target listed as ``partly`` was in a shutter of its own in another mask and
keeps those spectra.

To remove the targets of an observation, rerun it for them (the script prints
the command), then ``campfire deploy --obs <obs>``, which prunes what the
reduction no longer has. Targets with comments or a do-not-use mark are kept by the
prune and named in its plan.

    python scripts/list_duplicate_sources.py                    # every observation here
    python scripts/list_duplicate_sources.py --obs ember_uds_p3 --out duplicates.ecsv
"""

import argparse
import sys
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np
from astropy.io import fits
from astropy.table import Table

BATCH = 100     # names per query; PostgREST returns at most 1000 rows
COLUMNS = ('observation', 'dropped', 'kept', 'separation', 'along', 'partly', 'gratings',
           'redshift_auto', 'object', 'object_goes', 'redshift_inspected', 'quality')


def separations(metafile, dropped, kept):
    """Arcsec between two sources on the sky and along the slit (NaN when they
    are never in one shutter)."""
    from campfire_pipeline.nirspec.metafile import SHUTTER_PITCH_ARCSEC

    pos = {int(r['source_id']): (float(r['ra']), float(r['dec'])) for r in metafile.source_table}
    if dropped in pos and kept in pos:
        (ra1, dec1), (ra2, dec2) = pos[dropped], pos[kept]
        sky = 3600 * np.hypot((ra1 - ra2) * np.cos(np.radians(dec1)), dec1 - dec2)
    else:
        sky = np.nan
    table = metafile.shutter_table[metafile.shutter_table['msa_metadata_id'] == metafile.msametid]
    y = {}
    for sid in (dropped, kept):
        y[sid] = {tuple(int(r[c]) for c in ('dither_point_index', 'shutter_quadrant',
                                            'shutter_row', 'shutter_column')):
                  float(r['estimated_source_in_shutter_y'])
                  for r in table[table['source_id'] == sid]}
    along = [abs(y[dropped][k] - y[kept][k]) for k in y[dropped].keys() & y[kept].keys()]
    along = [a for a in along if np.isfinite(a)]
    return sky, max(along) * SHUTTER_PITCH_ARCSEC[1] if along else np.nan


def find_duplicates(obs_dir):
    """``{dropped: dict(kept, separation, along, partly)}`` over every mask of
    an observation, or ``None`` when it has no MSA metafile here."""
    from campfire_pipeline.nirspec.metafile import MetaFile, _source_rows

    # Per-source copies end in _msa_<source>.fits and do not match.
    paths = sorted(Path(obs_dir).glob('*_msa.fits'))
    if not paths:
        return None
    found, extracted = {}, set()
    for path in paths:
        with fits.open(path) as hdul:
            shutters, sources = Table(hdul[2].data), Table(hdul[3].data)
        for meta_id in np.unique(shutters['msa_metadata_id']):
            mf = MetaFile(None, str(path), meta_id, shutter_table=shutters, source_table=sources)
            duplicates = mf.duplicate_sources
            rows = shutters[shutters['msa_metadata_id'] == meta_id]
            extracted |= {int(s) for s in rows['source_id'][_source_rows(rows)]} - duplicates.keys()
            for sid, kept in duplicates.items():
                if sid not in found:
                    sky, along = separations(mf, sid, kept)
                    found[sid] = dict(kept=kept, separation=sky, along=along)
    for sid, row in found.items():
        row['partly'] = sid in extracted
    return found


def fetch(client, table, columns, key, values):
    """Rows of *table* whose *key* is one of *values*."""
    values, rows = sorted(values), []
    for i in range(0, len(values), BATCH):
        rows += (client.table(table).select(columns).in_(key, values[i:i + BATCH])
                 .execute().data or [])
    return rows


def deployed_rows(client, duplicates):
    """One row (COLUMNS) per duplicate that is deployed, from
    ``{observation: find_duplicates(...)}``."""
    names = {f'{obs}_{sid}': (obs, sid) for obs, found in duplicates.items() for sid in found}
    targets = {t['target_name']: t for t in fetch(
        client, 'targets', 'target_name, object_id', 'target_name', names)}
    spectra = defaultdict(list)
    for s in fetch(client, 'spectra', 'target_name, grating, redshift_auto', 'target_name', targets):
        spectra[s['target_name']].append(s)
    objects = {o['object_id']: o for o in fetch(
        client, 'objects', 'object_id, object_name, n_targets, redshift_inspected, redshift_quality',
        'object_id', {t['object_id'] for t in targets.values() if t['object_id'] is not None})}
    going = Counter(t['object_id'] for name, t in targets.items()
                    if not duplicates[names[name][0]][names[name][1]]['partly'])
    rows = []
    for name in sorted(targets, key=names.get):
        obs, sid = names[name]
        found, obj = duplicates[obs][sid], objects.get(targets[name]['object_id'], {})
        mine = sorted(spectra[name], key=lambda s: s['grating'])
        rows.append(dict(
            observation=obs, dropped=sid, kept=found['kept'],
            separation=round(float(found['separation']), 3), along=round(float(found['along']), 3),
            partly=found['partly'], gratings=','.join(s['grating'] for s in mine),
            redshift_auto=','.join('-' if s['redshift_auto'] is None else f"{s['redshift_auto']:.3f}"
                                   for s in mine),
            object=obj.get('object_name') or '',
            object_goes=bool(obj) and not found['partly']
            and obj['n_targets'] <= going[obj['object_id']],
            redshift_inspected=float(obj['redshift_inspected'])
            if obj.get('redshift_inspected') is not None else np.nan,
            quality=obj.get('redshift_quality') or 0))
    return rows


def report(rows):
    """The listing, as lines of text."""
    by_obs = defaultdict(list)
    for row in rows:
        by_obs[row['observation']].append(row)
    for obs, mine in sorted(by_obs.items()):
        yield f'\n{obs}: {len(mine)}'
        for r in mine:
            z = r['redshift_inspected']
            inspected = f'z={z:.3f}' if np.isfinite(z) else 'without a redshift'
            notes = [n for n, on in (
                ('partly', r['partly']), ('object goes', r['object_goes']),
                (f'INSPECTED {inspected}', r['object_goes'] and r['quality'] > 0)) if on]
            along = f", {r['along']:.2f}\" along" if np.isfinite(r['along']) else ''
            yield (f"  {r['dropped']} (kept {r['kept']}): {r['separation']:.2f}\" apart{along}; "
                   f"{r['gratings'] or 'no spectra'}; "
                   f"auto z {r['redshift_auto'] or '-'}; {r['object'] or 'no object'}"
                   + (f"  [{', '.join(notes)}]" if notes else ''))
        whole = [str(r['dropped']) for r in mine if not r['partly']]
        part = [str(r['dropped']) for r in mine if r['partly']]
        if whole:
            yield (f"  cfpipe nirspec run --obs {obs} --stage2a --stage3 --summary --overwrite "
                   f"--source-ids {' '.join(whole)}")
        if part:
            yield (f"  cfpipe nirspec run --obs {obs} --stage2a --stage2b --stage3 --zfit --summary "
                   f"--overwrite --source-ids {' '.join(part)}")
    lost = {r['object']: r['quality'] for r in rows if r['object_goes']}
    yield (f"\nDeployed duplicate targets: {len(rows)} in {len(by_obs)} observation(s). Objects that "
           f"would go with them: {len(lost)}, of which inspected: {sum(q > 0 for q in lost.values())}.")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('--obs', nargs='+', help='only these observations')
    parser.add_argument('--out', help='also write the rows to this ECSV file')
    parser.add_argument('--config', help='deploy config (default: as for campfire deploy)')
    parser.add_argument('--local', action='store_true', help='read the local database')
    args = parser.parse_args(argv)

    from campfire.deploy.config import load_config, resolve_products_dir
    from campfire.deploy.supabase import get_supabase_client

    root = resolve_products_dir() / 'nirspec'
    dirs = [root / o for o in args.obs] if args.obs else sorted(d for d in root.glob('*') if d.is_dir())
    duplicates = {d.name: find_duplicates(d) for d in dirs}
    client = get_supabase_client(load_config(args.config, local=args.local))
    rows = deployed_rows(client, {o: found for o, found in duplicates.items() if found})
    for line in report(rows):
        print(line)

    checked = {o for o, found in duplicates.items() if found is not None}
    if args.obs:
        missing = sorted(set(args.obs) - checked)
    else:
        deployed = {o['observation'] for o in client.table('observations')
                    .select('observation, latest_deployment_id').execute().data
                    if o['latest_deployment_id'] is not None}
        missing = sorted(deployed - checked)
    if missing:
        print(f"\nNot checked, no MSA metafile here (or no MSA data): {', '.join(missing)}")
    if args.out and rows:
        Table(rows=rows, names=COLUMNS).write(args.out, format='ascii.ecsv', overwrite=True)
        print(f'Wrote {args.out}')


if __name__ == '__main__':
    sys.exit(main())
