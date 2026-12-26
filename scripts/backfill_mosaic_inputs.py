#!/usr/bin/env python3
"""
One-time backfill of what each mosaic in the cloud was built from
(``mosaic_manifests``, ``mosaic_inputs``), for mosaics deployed before those
tables existed. New deploys record it.

Reads each active mosaic manifest from OSN once (read-only GETs), checks it
against the hash the registry has, and records it. Run it after
``backfill_exposure_wcs.py``: it ends with the number of exposures whose
drizzled WCS is not recorded (re-aligned since their mosaic was built).

A row is never changed, so after a stopped run start it again: every manifest is
read again, and what is already recorded is left as it is.

Runs in service-role mode. Usage:

    CAMPFIRE_DEPLOY_MODE=service-role python scripts/backfill_mosaic_inputs.py \\
        [--dry-run] [--limit N] [--workers 8] [--field NAME]
"""
from __future__ import annotations

import argparse
import hashlib
import sys
from concurrent.futures import ThreadPoolExecutor

from tqdm import tqdm

from campfire.deploy.backend import make_s3_client, resolve_backend
from campfire.deploy.config import load_config
from campfire.deploy.mosaic_inputs import insert_manifests, manifest_rows, without_wcs
from campfire.deploy.supabase import get_supabase_client
from campfire.modality import IMAGING

PAGE = 1000
BATCH = 25
TYPES = [f'{instrument}_mosaic_manifest' for instrument in IMAGING.instruments]


def fetch_manifests(sb, field: str | None) -> list[dict]:
    """The active registry rows of the mosaic manifests."""
    rows: list[dict] = []
    while True:
        q = (sb.table('storage_objects').select('id, storage_key, content_hash').in_('product_type', TYPES)
             .eq('root', 'live').eq('status', 'active').order('id'))
        if field:
            q = q.eq('field', field)
        page = q.range(len(rows), len(rows) + PAGE - 1).execute().data or []
        rows += page
        if len(page) < PAGE:
            return rows


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--dry-run', action='store_true')
    ap.add_argument('--limit', type=int, default=None, help='stop after N manifests (rehearsal)')
    ap.add_argument('--workers', type=int, default=8)
    ap.add_argument('--field', help='only this field')
    args = ap.parse_args(argv)

    config = load_config(service_role=True)
    sb = get_supabase_client(config)
    bcfg = resolve_backend(config, 'osn')
    s3 = make_s3_client(bcfg, max_pool_connections=max(8, args.workers))

    manifests = fetch_manifests(sb, args.field)
    print(f'{len(manifests)} mosaic manifests')
    manifests = manifests[:args.limit]

    def work(row: dict):
        try:
            data = s3.get_object(Bucket=bcfg.bucket, Key=row['storage_key'])['Body'].read()
            if f'sha256:{hashlib.sha256(data).hexdigest()}' != row['content_hash']:
                raise ValueError('the file does not match its registry hash')
            return manifest_rows(row['storage_key'], data), None
        except Exception as e:  # noqa: BLE001 - reported, and the run goes on
            return None, f"{row['storage_key']}: {type(e).__name__}: {e}"

    records, errors = [], []
    with ThreadPoolExecutor(max_workers=args.workers) as pool, tqdm(total=len(manifests), unit='file') as bar:
        for i in range(0, len(manifests), BATCH):
            batch = []
            for record, error in pool.map(work, manifests[i:i + BATCH]):
                bar.update()
                if error:
                    errors.append(error)
                else:
                    batch.append(record)
            if batch and not args.dry_run:
                insert_manifests(sb, batch)
            records += batch

    lost = without_wcs(sb, records)
    print(f'Done: {len(records)} manifests, {sum(len(r) for _, r in records)} inputs, errors={len(errors)}; '
          f'{len(lost)} exposure(s) without the WCS they were drizzled with')
    if args.dry_run:
        print('(dry run: nothing written)')
    for e in errors[:10]:
        print('  ', e)
    return 1 if errors else 0


if __name__ == '__main__':
    sys.exit(main())
