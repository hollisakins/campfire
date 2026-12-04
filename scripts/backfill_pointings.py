#!/usr/bin/env python3
"""
One-time backfill: rebuild ``observations.pointings`` with one row per MSA mask.

Pointings tables built before this fix grouped exposures by MSAMETID
alone. Every visit's MSA metafile numbers its configurations from 1, so a
multi-visit observation had masks at different positions merged into one row
whose center (and footprint) is the average of positions never observed, and
repeats of one mask were listed as separate rows.

For each deployed observation with pointings, this rebuilds the table from
the per-exposure canonical files' headers: read locally when the products are
on this machine (``$CAMPFIRE_ROOT/products/nirspec/<obs>/``), otherwise from
the deployed copies on OSN with ranged GETs of the first few header blocks
(no full downloads). It reports how each observation changes; with
``--apply`` it writes the ``pointings`` JSONB (and, for local observations,
``<obs>_pointings.ecsv`` so the next deploy agrees), then refreshes the
observations overview cache.

Every rebuilt row gains ``visit_ids``, so ``--apply`` rewrites every
observation it can rebuild, including those whose geometry was already right.
Observations with no deployed pointings (not deployed yet) are left alone.

Usage:
    python scripts/backfill_pointings.py [--obs NAME ...]                 # report only
    python scripts/backfill_pointings.py [--obs NAME ...] --apply
    python scripts/backfill_pointings.py --source local                    # skip OSN
"""

from __future__ import annotations

import argparse
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import PurePosixPath

from astropy.io import fits

from campfire.deploy.backend import make_s3_client, resolve_backend
from campfire.deploy.config import load_config, load_observations
from campfire.deploy.discover import load_pointings_ecsv
from campfire.deploy.supabase import (
    get_supabase_client,
    refresh_observations_overview,
    update_observation_pointings,
)
from campfire_layout import Scope, dir_for
from campfire_pipeline.metadata.pointings import (
    CANONICAL_RE,
    generate_pointings_table,
    plan_header_reads,
    pointings_table_from_headers,
    write_pointings_ecsv,
)

PAGE = 1000
BLOCK = 2880
FIRST_READ = 40 * BLOCK  # both headers of a canonical file fit well inside this


def fetch_deployed(sb, names: list[str] | None) -> dict[str, list]:
    out: dict[str, list] = {}
    offset = 0
    while True:
        q = sb.table('observations').select('name,pointings').order('name')
        if names:
            q = q.in_('name', names)
        rows = q.range(offset, offset + PAGE - 1).execute().data or []
        for r in rows:
            out[r['name']] = r['pointings'] or []
        if len(rows) < PAGE:
            return out
        offset += PAGE


def fetch_canonical_keys(sb, obs: str) -> dict[str, str]:
    """Basename -> storage key of the observation's live canonical files on OSN."""
    out: dict[str, str] = {}
    offset = 0
    while True:
        rows = (sb.table('storage_objects').select('storage_key')
                .eq('observation', obs).eq('root', 'live').eq('backend', 'osn')
                .like('storage_key', '%_nrs%').order('storage_key')
                .range(offset, offset + PAGE - 1).execute().data) or []
        for r in rows:
            name = PurePosixPath(r['storage_key']).name
            if CANONICAL_RE.search(name):
                out[name] = r['storage_key']
        if len(rows) < PAGE:
            return out
        offset += PAGE


def _header_end(buf: bytes, start: int) -> int | None:
    """Offset just past the header block holding END, or None if not in buf."""
    for off in range(start, len(buf) - BLOCK + 1, BLOCK):
        block = buf[off:off + BLOCK]
        for card in range(0, BLOCK, 80):
            if block[card:card + 8] == b'END     ':
                return off + BLOCK
    return None


def _data_size(h: fits.Header) -> int:
    if h.get('NAXIS', 0) == 0:
        return 0
    n = abs(h['BITPIX']) // 8 * h.get('GCOUNT', 1)
    count = 1
    for i in range(1, h['NAXIS'] + 1):
        count *= h[f'NAXIS{i}']
    n *= count + h.get('PCOUNT', 0)
    return -(-n // BLOCK) * BLOCK


def read_remote_headers(s3, bucket: str, key: str) -> tuple[fits.Header, fits.Header]:
    """Primary and first-extension headers of a FITS object, via ranged GETs."""
    size = FIRST_READ
    while True:
        buf = s3.get_object(Bucket=bucket, Key=key, Range=f'bytes=0-{size - 1}')['Body'].read()
        end0 = _header_end(buf, 0)
        if end0 is not None:
            h0 = fits.Header.fromstring(buf[:end0].decode('ascii'))
            start1 = end0 + _data_size(h0)
            end1 = _header_end(buf, start1) if start1 < len(buf) else None
            if end1 is not None:
                return h0, fits.Header.fromstring(buf[start1:end1].decode('ascii'))
        if len(buf) < size:
            raise ValueError(f'{key}: headers not found in the file')
        size *= 4


def rebuild_remote(sb, s3, bucket: str, name: str, field: str, workers: int):
    keys = fetch_canonical_keys(sb, name)
    if not keys:
        return None
    reps, sources = plan_header_reads(keys)

    def one(item):
        k, fname = item
        try:
            return k, read_remote_headers(s3, bucket, keys[fname])
        except Exception as e:  # report and rebuild from the rest
            print(f'  {name}: {fname}: {e}', file=sys.stderr)
            return k, None

    with ThreadPoolExecutor(workers) as pool:
        headers = {k: h for k, h in pool.map(one, reps.items()) if h is not None}
    return pointings_table_from_headers(name, field, headers, sources)


def _geometry(pointings: list[dict]) -> list[tuple]:
    return sorted((round(p['ra_center'], 4), round(p['dec_center'], 4),
                   round(p['pa_aper'], 1), p['n_exposures']) for p in pointings)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    ap.add_argument('--obs', action='append', help='observation name (repeatable); default: all deployed')
    ap.add_argument('--source', choices=('auto', 'local'), default='auto',
                    help='auto: local products, else OSN headers (default); local: skip OSN')
    ap.add_argument('--workers', type=int, default=16, help='parallel OSN header reads')
    ap.add_argument('--apply', action='store_true', help='write the database (and local ECSVs)')
    args = ap.parse_args()

    config = load_config(None, local=False)
    sb = get_supabase_client(config)
    deployed = fetch_deployed(sb, args.obs)
    for name in sorted(set(args.obs or ()) - set(deployed)):
        print(f'{name}: not in the database, skipped')
    try:
        observations = load_observations()
    except Exception:
        observations = {}
    s3 = bucket = None
    if args.source == 'auto':
        bcfg = resolve_backend(config, 'osn')
        s3, bucket = make_s3_client(bcfg, max_pool_connections=args.workers), bcfg.bucket

    changed: dict[str, tuple] = {}
    unchanged, undeployed, missing = [], [], []
    n_geom = 0
    print(f'{"observation":<36} {"source":<6} {"deployed":>8} {"rebuilt":>7}  change')
    for name, old in sorted(deployed.items()):
        if not old:
            undeployed.append(name)
            continue
        field = (observations.get(name) or {}).get('field', '')
        obs_dir = dir_for('nirspec_spec', Scope(obs=name))
        local = obs_dir.is_dir() and any(CANONICAL_RE.search(p.name) for p in obs_dir.glob('*.fits'))
        if local:
            source, table = 'local', generate_pointings_table(name, obs_dir, field)
        elif s3 is not None:
            source, table = 'osn', rebuild_remote(sb, s3, bucket, name, field, args.workers)
        else:
            source, table = '', None
        if table is None or len(table) == 0:
            missing.append(name)
            continue
        with tempfile.TemporaryDirectory() as tmp:
            new = load_pointings_ecsv(write_pointings_ecsv(table, tmp, name))
        if _geometry(old) != _geometry(new):
            what = 'geometry'
            n_geom += 1
        elif any('visit_ids' not in p for p in old):
            what = 'visit_ids only'
        else:
            unchanged.append(name)
            continue
        print(f'{name:<36} {source:<6} {len(old):>8} {len(new):>7}  {what}', flush=True)
        changed[name] = (obs_dir if local else None, table, new)

    print(f'\n{len(changed)} to rewrite ({n_geom} with wrong geometry), '
          f'{len(unchanged)} already current, {len(undeployed)} with no deployed pointings')
    if missing:
        print(f'{len(missing)} could not be rebuilt (no canonical files found): ' + ', '.join(missing))

    if not args.apply:
        print('\nReport only; rerun with --apply to write.')
        return 0

    for name, (obs_dir, table, new) in changed.items():
        if obs_dir is not None:
            write_pointings_ecsv(table, obs_dir, name)
        if update_observation_pointings(sb, name, new) == 0:
            print(f'{name}: observation row vanished, not updated', file=sys.stderr)
    if changed:
        refresh_observations_overview(sb)
    print(f'Wrote {len(changed)} observation(s).')
    return 0


if __name__ == '__main__':
    sys.exit(main())
