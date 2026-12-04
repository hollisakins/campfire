#!/usr/bin/env python3
"""
One-time backfill: rebuild ``observations.pointings`` with one row per MSA mask.

Pointings tables built before this fix grouped exposures by MSAMETID alone.
Every visit's MSA metafile numbers its configurations from 1, so a multi-visit
observation had masks at different positions merged into one row whose center
(and footprint) is the average of positions never observed, and one mask
observed again was listed as several rows.

For each deployed observation with pointings, this rebuilds the table from

- the per-exposure canonical files' headers (pointing, MSAMETID, exposure
  time): read locally when the products are on this machine
  (``$CAMPFIRE_ROOT/products/nirspec/<obs>/``), otherwise from the deployed
  copies on OSN with ranged GETs of the first few header blocks;
- the original MSA metafiles of its visits (which configurations open the
  same shutters): from the local products directory, otherwise downloaded
  from MAST into ``--metafile-dir`` (a throwaway cache; proprietary programs
  need ``$MAST_API_TOKEN``).

It reports how each observation changes; with ``--apply`` it writes the
``pointings`` JSONB (and, for local observations, ``<obs>_pointings.ecsv`` so
the next deploy agrees), then refreshes the observations overview cache.

Every rebuilt row gains ``visit_ids``, so ``--apply`` rewrites every
observation it can rebuild, including those whose geometry was already right.
Observations with no deployed pointings (not deployed yet) are left alone, and
those without canonical files anywhere are listed: they need a redeploy.

Usage:
    python scripts/backfill_pointings.py [--obs NAME ...]                 # report only
    python scripts/backfill_pointings.py [--obs NAME ...] --apply
"""

from __future__ import annotations

import argparse
import os
import sys
import tempfile
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path, PurePosixPath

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
from campfire_pipeline.common.query import download_files, search_products_tap
from campfire_pipeline.metadata.pointings import (
    CANONICAL_RE,
    METAFILE_RE,
    plan_header_reads,
    pointings_table_from_headers,
    read_mask_shutters,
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
    count = 1
    for i in range(1, h['NAXIS'] + 1):
        count *= h[f'NAXIS{i}']
    n = abs(h['BITPIX']) // 8 * h.get('GCOUNT', 1) * (count + h.get('PCOUNT', 0))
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


def local_reads(obs_dir: Path) -> dict:
    if not obs_dir.is_dir():
        return {}
    return plan_header_reads(p.name for p in obs_dir.glob('*.fits') if CANONICAL_RE.search(p.name))


def local_headers(obs_dir: Path, reps: dict) -> dict:
    return {k: (fits.getheader(obs_dir / n, 0), fits.getheader(obs_dir / n, 1))
            for k, n in reps.items()}


def remote_headers(s3, bucket: str, name: str, keys: dict, workers: int) -> dict | None:
    """Headers of every deployed exposure, or None if any read failed: a
    rebuild from the rest would drop exposures from the written pointings."""
    reps = plan_header_reads(keys)

    def one(item):
        k, fname = item
        try:
            return k, read_remote_headers(s3, bucket, keys[fname])
        except Exception as e:
            print(f'  {name}: {fname}: {e}', file=sys.stderr)
            return k, None

    with ThreadPoolExecutor(workers) as pool:
        got = dict(pool.map(one, reps.items()))
    return None if any(h is None for h in got.values()) else got


class MetafileCache:
    """Original MSA metafiles per visit: local products first, then MAST."""

    def __init__(self, cache_dir: Path, token: str | None, workers: int):
        self.dir, self.token, self.workers = cache_dir, token, workers
        self.listed: set[tuple[int, int]] = set()   # (program, obs) queried on MAST
        self.on_mast: dict[str, list[dict]] = defaultdict(list)  # visit -> products

    def paths(self, visits: set[str], local_dir: Path | None) -> list[Path]:
        found, need = [], set()
        for v in visits:
            mine = sorted(local_dir.glob(f'jw{v}_*_msa.fits')) if local_dir else []
            mine = [p for p in mine if METAFILE_RE.match(p.name)]
            found += mine
            if not mine:
                need.add(v)
        by_prog = defaultdict(set)
        for v in need:
            if (int(v[:5]), int(v[5:8])) not in self.listed:
                by_prog[int(v[:5])].add(int(v[5:8]))
        for prog, obs_ids in by_prog.items():
            try:
                _, aux = search_products_tap(prog, obs_ids=sorted(obs_ids))
            except Exception as e:
                print(f'  MAST query for program {prog} failed: {e}', file=sys.stderr)
                continue
            self.listed |= {(prog, o) for o in obs_ids}
            for f in aux:
                if METAFILE_RE.match(f['filename']):
                    self.on_mast[f['filename'][2:13]].append(f)
        todo = []
        for v in need:
            for f in self.on_mast.get(v, []):
                path = self.dir / f['filename']
                if not path.exists():
                    todo.append({**f, '_path': path})
                found.append(path)
        if todo:
            errors = download_files(todo, token=self.token, workers=self.workers, desc='metafiles')
            for e in errors or ():
                print(f'  metafile download failed: {e}', file=sys.stderr)
        return [p for p in found if p.exists()]


def _geometry(pointings: list[dict]) -> list[tuple]:
    return sorted((round(p['ra_center'], 4), round(p['dec_center'], 4),
                   round(p['pa_aper'], 1), p['n_exposures']) for p in pointings)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    ap.add_argument('--obs', action='append', help='observation name (repeatable); default: all deployed')
    ap.add_argument('--metafile-dir', type=Path, help='cache for metafiles from MAST (default: a temp dir)')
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
    bcfg = resolve_backend(config, 'osn')
    s3 = make_s3_client(bcfg, max_pool_connections=args.workers)
    cache_dir = args.metafile_dir or Path(tempfile.mkdtemp(prefix='msa_metafiles_'))
    cache_dir.mkdir(parents=True, exist_ok=True)
    metafiles = MetafileCache(cache_dir, os.environ.get('MAST_API_TOKEN'), workers=4)

    changed: dict[str, tuple] = {}
    unchanged, undeployed, missing, unfolded, failed = [], [], [], [], []
    n_geom = 0
    print(f'{"observation":<36} {"source":<6} {"deployed":>8} {"rebuilt":>7}  change')
    for name, old in sorted(deployed.items()):
        if not old:
            undeployed.append(name)
            continue
        field = (observations.get(name) or {}).get('field', '')
        obs_dir = dir_for('nirspec_spec', Scope(obs=name))
        # Local files only when they cover every deployed exposure; otherwise
        # a partial download would overwrite the full set with a subset.
        keys = fetch_canonical_keys(sb, name)
        local_reps = local_reads(obs_dir)
        local = bool(local_reps) and set(plan_header_reads(keys)) <= set(local_reps)
        if local:
            headers = local_headers(obs_dir, local_reps)
        else:
            headers = remote_headers(s3, bcfg.bucket, name, keys, args.workers)
            if headers is None:
                failed.append(name)
                continue
        if not headers:
            missing.append(name)
            continue
        visits = {str(h0.get('VISIT_ID', '')) for h0, _ in headers.values()} - {''}
        masks = read_mask_shutters(metafiles.paths(visits, obs_dir if obs_dir.is_dir() else None))
        if visits - {v for v, _ in masks}:
            unfolded.append(name)
        table = pointings_table_from_headers(name, field, headers, masks)
        if len(table) == 0:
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
        source = 'local' if local else 'osn'
        print(f'{name:<36} {source:<6} {len(old):>8} {len(new):>7}  {what}', flush=True)
        changed[name] = (obs_dir if local else None, table, new)

    print(f'\n{len(changed)} to rewrite ({n_geom} with wrong geometry), '
          f'{len(unchanged)} already current, {len(undeployed)} with no deployed pointings')
    if unfolded:
        print(f'{len(unfolded)} missing a visit metafile (those configurations left unfolded): '
              + ', '.join(unfolded))
    if missing:
        print(f'{len(missing)} could not be rebuilt (no canonical files found): ' + ', '.join(missing))
    if failed:
        print(f'{len(failed)} skipped, left as deployed (a header read failed; rerun them): '
              + ', '.join(failed))
    print(f'metafiles cached in {cache_dir}')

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
