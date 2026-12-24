#!/usr/bin/env python3
"""
One-time backfill of what each published spectrum covers and how it was made:
``wave_min``, ``wave_max``, ``gap_min``, ``gap_max``, ``extraction`` and
``exposures`` of ``spectra``, read from the deployed ``_spec.fits`` files.

New deploys write them from the summary ECSV; this fills the rows from before
the columns. Each file is read once from OSN (read-only GETs) with the
pipeline's own reader (``campfire_pipeline.metadata.coverage``). Rows that
have a ``wave_min`` are skipped, so a stopped run goes on where it was when
started again. A spectrum with no valid pixel keeps NULL and is read again by
a later run.

Every written row's ``updated_at`` moves (``bump_spectra_updated_at``), so
incremental-sync clients see each backfilled spectrum as changed once; run it
in one pass.

Runs in service-role mode. Usage:

    CAMPFIRE_DEPLOY_MODE=service-role python scripts/backfill_spectrum_coverage.py \\
        [--dry-run] [--limit N] [--workers 8] [--obs NAME]

``--dry-run --limit 20`` is the rehearsal (prints the values, writes nothing).
"""
from __future__ import annotations

import argparse
import io
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed

from astropy.io import fits
from tqdm import tqdm

from campfire.deploy.backend import make_s3_client, resolve_backend
from campfire.deploy.config import load_config
from campfire.deploy.supabase import get_supabase_client
from campfire_layout import parse_key, storage_key
from campfire_layout.keys import KeyScheme
from campfire_pipeline.metadata.coverage import read_coverage

PAGE = 1000


def fetch_pending(sb, obs: str | None, limit: int | None) -> list[dict]:
    """Spectra without a wavelength range, keyset-paged on ``spectrum_id``."""
    rows: list[dict] = []
    after = 0
    while True:
        q = (sb.table('spectra').select('spectrum_id, spectrum_name, fits_path')
             .is_('wave_min', 'null').gt('spectrum_id', after).order('spectrum_id').limit(PAGE))
        if obs:
            q = q.eq('observation', obs)
        page = q.execute().data or []
        rows.extend(r for r in page if r.get('fits_path'))
        if limit and len(rows) >= limit:
            return rows[:limit]
        if len(page) < PAGE:
            return rows
        after = page[-1]['spectrum_id']


def spec_key(fits_path: str) -> str:
    """Canonical key of a ``spectra.fits_path`` (either scheme)."""
    pk = parse_key(fits_path)
    return storage_key(pk.product_type, pk.scope, pk.filename, scheme=KeyScheme.CANONICAL)


def coverage_of(body: bytes) -> dict:
    with fits.open(io.BytesIO(body)) as hdul:
        return read_coverage(hdul)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--dry-run', action='store_true')
    ap.add_argument('--limit', type=int, default=None, help='stop after N rows (rehearsal)')
    ap.add_argument('--workers', type=int, default=8)
    ap.add_argument('--obs', help='only this observation')
    args = ap.parse_args(argv)

    config = load_config(service_role=True)
    sb = get_supabase_client(config)
    bcfg = resolve_backend(config, 'osn')
    s3 = make_s3_client(bcfg, max_pool_connections=max(8, args.workers))

    rows = fetch_pending(sb, args.obs, args.limit)
    print(f"{len(rows)} spectra without a wavelength range")
    if not rows:
        return 0

    def work(row: dict) -> tuple[dict, dict | None, str]:
        try:
            body = s3.get_object(Bucket=bcfg.bucket, Key=spec_key(row['fits_path']))['Body'].read()
            return row, coverage_of(body), 'ok'
        except Exception as e:  # noqa: BLE001
            return row, None, f'error: {e}'

    def write(rid: int, patch: dict) -> None:
        """One row UPDATE (a column-subset upsert on spectra fails NOT NULL
        before ON CONFLICT), with a fresh client after a dropped connection."""
        nonlocal sb
        for attempt in range(3):
            try:
                sb.table('spectra').update(patch).eq('spectrum_id', rid).execute()
                return
            except Exception:  # noqa: BLE001
                if attempt == 2:
                    raise
                sb = get_supabase_client(config)

    counts: dict[str, int] = {}
    errors: list[str] = []
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        futures = [pool.submit(work, r) for r in rows]
        for fut in tqdm(as_completed(futures), total=len(futures), unit='file'):
            row, patch, status = fut.result()
            kind = status.split(':')[0]
            if patch is not None and patch['wave_min'] is None:
                kind = 'no-valid-pixel'
            counts[kind] = counts.get(kind, 0) + 1
            if patch is None:
                errors.append(f"{row['spectrum_name']}: {status}")
            elif args.dry_run:
                if args.limit and args.limit <= 50:
                    print(f"  {row['spectrum_name']}  {patch}")
            else:
                write(row['spectrum_id'], patch)

    print("Done:", ', '.join(f"{k}={v}" for k, v in sorted(counts.items())))
    if args.dry_run:
        print("(dry run: nothing written)")
    for e in errors[:10]:
        print("  ", e)
    return 1 if errors else 0


if __name__ == '__main__':
    sys.exit(main())
