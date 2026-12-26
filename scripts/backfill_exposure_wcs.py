#!/usr/bin/env python3
"""
One-time backfill of the WCS and exposure time of the imaging exposures that
were deployed before ``exposure_wcs`` existed.

New deploys record both. This reads the headers of every deployed exposure
without a WCS row from OSN: the first 64 kB of the file (read-only ranged GETs),
or the whole file for an ACS exposure, whose WCS names lookup tables further in.
For each it writes ``exposures.exposure_time`` and the ``exposure_wcs`` row,
and ``storage_objects.wcs_hash`` where that is NULL (rows from before the
column).

Where the registry has a hash and the file's own differs, nothing is written
and the exposure is listed. That is expected of ACS exposures deployed before
the hash covered their lookup tables: the next deploy sends them again and
records them.

The WCS row is written last, so a stopped run goes on where it was when
started again. A WCS row is never changed, so running it twice is harmless.

Runs in service-role mode. Usage:

    CAMPFIRE_DEPLOY_MODE=service-role python scripts/backfill_exposure_wcs.py \\
        [--dry-run] [--limit N] [--workers 16] [--field NAME]

``--dry-run --limit 20`` is the rehearsal (prints the values, writes nothing).
"""
from __future__ import annotations

import argparse
import io
import sys
import warnings
from concurrent.futures import ThreadPoolExecutor

from astropy.io import fits
from astropy.utils.exceptions import AstropyWarning
from tqdm import tqdm

from campfire.deploy.backend import make_s3_client, resolve_backend
from campfire.deploy.config import load_config
from campfire.deploy.nircam import _exposure_time, insert_exposure_wcs, wcs_record
from campfire.deploy.supabase import get_supabase_client
from campfire.exposure_wcs import read_wcs
from campfire.modality import exposure_types
from campfire.storage.hashing import _wcs_digest_from_hdul
from campfire_layout import parse_key

PAGE = 1000
BATCH = 200
FIRST_READ = 64 * 1024
TABLE_CARDS = ('CPDIS1', 'CPDIS2', 'D2IMDIS1', 'D2IMDIS2')


def _pages(query):
    """Every row of ``query()``, a fresh ordered builder per page."""
    start = 0
    while True:
        page = query().range(start, start + PAGE - 1).execute().data or []
        yield from page
        if len(page) < PAGE:
            return
        start += PAGE


def fetch_pending(sb, field: str | None) -> list[dict]:
    """The active registry rows of exposures whose WCS is not recorded."""
    def stored():
        q = (sb.table('storage_objects').select('id, storage_key, wcs_hash')
             .in_('product_type', list(exposure_types())).eq('root', 'live').eq('status', 'active').order('id'))
        return q.eq('field', field) if field else q

    def recorded():
        q = sb.table('exposure_wcs').select('instrument, field, filter, filename, wcs_hash')
        for column in ('instrument', 'field', 'filter', 'filename', 'wcs_hash'):
            q = q.order(column)
        return q.eq('field', field) if field else q

    have = {(r['instrument'], r['field'], r['filter'], r['filename'], r['wcs_hash']) for r in _pages(recorded)}
    pending = []
    for row in _pages(stored):
        pk = parse_key(row['storage_key'])
        instrument = pk.product_type.removesuffix('_exposure')
        key = (instrument, pk.scope.field, pk.scope.filt, pk.filename.removesuffix('.fits'))
        if (*key, row['wcs_hash']) not in have:
            pending.append({**row, 'key': key})
    return pending


def read_exposure(s3, bucket: str, storage_key: str) -> tuple:
    """``(wcs_hash, ExposureWCS, exposure time)`` of an exposure in the cloud."""
    def parse(body: bytes, partial: bool = False):
        with warnings.catch_warnings():
            warnings.simplefilter('ignore', AstropyWarning)  # "File may have been truncated"
            with fits.open(io.BytesIO(body)) as hdul:
                header = hdul['SCI'].header
                if partial and any(k in header for k in TABLE_CARDS):
                    return None
                return _wcs_digest_from_hdul(hdul), read_wcs(hdul), _exposure_time(hdul[0].header, header)

    head = s3.get_object(Bucket=bucket, Key=storage_key, Range=f'bytes=0-{FIRST_READ - 1}')['Body'].read()
    try:
        found = parse(head, partial=len(head) == FIRST_READ)
    except (KeyError, OSError):   # the headers go on past the first read
        found = None
    return found or parse(s3.get_object(Bucket=bucket, Key=storage_key)['Body'].read())


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--dry-run', action='store_true')
    ap.add_argument('--limit', type=int, default=None, help='stop after N exposures (rehearsal)')
    ap.add_argument('--workers', type=int, default=16)
    ap.add_argument('--field', help='only this field')
    args = ap.parse_args(argv)

    config = load_config(service_role=True)
    sb = get_supabase_client(config)
    bcfg = resolve_backend(config, 'osn')
    s3 = make_s3_client(bcfg, max_pool_connections=max(8, args.workers))

    pending = fetch_pending(sb, args.field)
    print(f'{len(pending)} deployed exposures without a recorded WCS')
    pending = pending[:args.limit]

    def work(row: dict):
        try:
            return row, read_exposure(s3, bcfg.bucket, row['storage_key']), None
        except Exception as e:  # noqa: BLE001 - reported, and the run goes on
            return row, None, f'{type(e).__name__}: {e}'

    def execute(build) -> None:
        """Run ``build(client)``, with a fresh client after a dropped connection."""
        nonlocal sb
        for attempt in range(3):
            try:
                build(sb)
                return
            except Exception:  # noqa: BLE001
                if attempt == 2:
                    raise
                sb = get_supabase_client(config)

    def write(row: dict, digest: str, exposure_time) -> None:
        instrument, field, filt, filename = row['key']
        if exposure_time is not None:
            execute(lambda c: c.table('exposures').update({'exposure_time': exposure_time})
                    .eq('instrument', instrument).eq('field', field).eq('filter', filt)
                    .eq('filename', filename).execute())
        if row['wcs_hash'] is None:
            # is_: a deploy may have written the row since it was listed
            execute(lambda c: c.table('storage_objects').update({'wcs_hash': digest})
                    .eq('id', row['id']).is_('wcs_hash', 'null').execute())

    done, differ, errors = 0, [], []
    with ThreadPoolExecutor(max_workers=args.workers) as pool, tqdm(total=len(pending), unit='file') as bar:
        for i in range(0, len(pending), BATCH):
            records = []
            for row, found, error in pool.map(work, pending[i:i + BATCH]):
                bar.update()
                if error:
                    errors.append(f"{row['storage_key']}: {error}")
                    continue
                digest, wcs, exposure_time = found
                if row['wcs_hash'] not in (None, digest):
                    differ.append(row['storage_key'])
                    continue
                done += 1
                if args.dry_run:
                    if args.limit and args.limit <= 50:
                        print(f"  {row['storage_key']}  {exposure_time} s  {wcs.row['crval1']:.6f} {wcs.row['crval2']:.6f}"
                              f"{'' if row['wcs_hash'] else '  (hash was NULL)'}")
                    continue
                write(row, digest, exposure_time)
                records.append(wcs_record(*row['key'], digest, wcs))
            if records:
                execute(lambda c: insert_exposure_wcs(c, records))

    print(f'Done: recorded={done}, hash differs={len(differ)}, errors={len(errors)}')
    if args.dry_run:
        print('(dry run: nothing written)')
    for title, items in (('Hash differs from the registry (left for the next deploy):', differ), ('Errors:', errors)):
        if items:
            print(title)
            for item in items[:10]:
                print('  ', item)
    return 1 if errors else 0


if __name__ == '__main__':
    sys.exit(main())
