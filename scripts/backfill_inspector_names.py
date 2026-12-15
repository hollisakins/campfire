#!/usr/bin/env python3
"""
One-time backfill: fill ``objects.last_inspected_by`` (the inspector's name)
for rows inspected before the column held a name.

``last_inspected_by`` used to hold the account id; that moved to
``last_inspected_by_uuid`` and the name is stamped at inspection by the
``stamp_inspector`` trigger. Rows inspected earlier have the id and no name.
This fills the name from ``user_profiles`` (full name, else username) and
never overwrites one. An account without a profile keeps NULL.

Live rows only. A release copies the name when it freezes, and its frozen rows
(``dr_objects``) are not rewritten: run this before the first release is
frozen. Rows frozen earlier (rehearsals) keep no name; purge and re-freeze them.

Every written row's ``updated_at`` moves, so incremental-sync clients see each
backfilled object as changed once and pick the name up; run it in one pass.
Resumable: a rerun only touches rows still without a name.

Usage:
    CAMPFIRE_DEPLOY_MODE=service-role python scripts/backfill_inspector_names.py [--dry-run]
"""

from __future__ import annotations

import argparse
from collections import defaultdict
from datetime import datetime, timezone

from campfire.deploy.config import load_config
from campfire.deploy.supabase import get_supabase_client

PAGE = 1000
CHUNK = 200  # ids per UPDATE: keeps the request line under the gateway's limit


def fetch_rows(sb) -> list[dict]:
    rows: list[dict] = []
    last = None
    while True:
        q = (sb.table('objects').select('object_id, last_inspected_by_uuid')
             .not_.is_('last_inspected_by_uuid', 'null').is_('last_inspected_by', 'null')
             .order('object_id').limit(PAGE))
        if last is not None:
            q = q.gt('object_id', last)
        page = q.execute().data or []
        rows.extend(page)
        if len(page) < PAGE:
            return rows
        last = page[-1]['object_id']


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--dry-run', action='store_true')
    args = ap.parse_args()

    sb = get_supabase_client(load_config(service_role=True))
    names = {p['user_id']: (p.get('full_name') or p.get('username'))
             for p in sb.table('user_profiles').select('user_id, full_name, username').limit(100000).execute().data}
    rows = fetch_rows(sb)
    by_inspector: dict[str, list[int]] = defaultdict(list)
    for r in rows:
        by_inspector[r['last_inspected_by_uuid']].append(r['object_id'])
    print(f"{len(rows)} inspected objects without a name, {len(by_inspector)} inspectors")

    written = unnamed = 0
    for uid, ids in sorted(by_inspector.items(), key=lambda kv: -len(kv[1])):
        name = names.get(uid)
        if not name:
            unnamed += len(ids)
            print(f"  no profile name for one account: {len(ids)} objects left without a name")
            continue
        print(f"  {name}: {len(ids)} objects")
        if args.dry_run:
            continue
        for i in range(0, len(ids), CHUNK):
            chunk = ids[i:i + CHUNK]
            (sb.table('objects')
             .update({'last_inspected_by': name, 'updated_at': datetime.now(timezone.utc).isoformat()})
             .in_('object_id', chunk).is_('last_inspected_by', 'null').execute())
            written += len(chunk)
    print(f"{'would write' if args.dry_run else 'wrote'} {written if not args.dry_run else len(rows) - unnamed} rows; {unnamed} without a profile name")
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
