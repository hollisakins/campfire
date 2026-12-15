#!/usr/bin/env python3
"""
Migrate inspection data when observations are redefined (split or merged).

Cross-matches old targets to new targets by RA/Dec and moves the target
comments onto the new targets. Inspection lives on the objects, which the
field reconcile keeps; targets carry none. A 1:1 rename is
``campfire deploy rename-migrate``.

Handles both 1:N splits (one old → many new) and N:1 merges (many old → one new).

Usage:
    # 1:N split (OCEANS)
    python scripts/migrate_observation.py \
        --old-obs oceans \
        --new-obs oceans_p2,oceans_p3,oceans_p4,oceans_p5 \
        --dry-run

    # N:1 merge (RUBIES)
    python scripts/migrate_observation.py \
        --old-obs rubies_uds_p11,rubies_uds_p12,rubies_uds_p13 \
        --new-obs rubies_uds_p1 \
        --dry-run

    # Apply
    python scripts/migrate_observation.py \
        --old-obs rubies_uds_p11,rubies_uds_p12,rubies_uds_p13 \
        --new-obs rubies_uds_p1

    # Delete old observations after verifying migration
    python scripts/migrate_observation.py \
        --old-obs rubies_uds_p11,rubies_uds_p12,rubies_uds_p13 \
        --new-obs rubies_uds_p1 \
        --delete-old
"""

import argparse
import os
from collections import defaultdict
import sys

from astropy.coordinates import SkyCoord, search_around_sky
import astropy.units as u

# Add the unified campfire package to path (also pip-installed via -e ./python)
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'python'))
from campfire.deploy.config import load_config as load_deploy_config
from campfire.deploy.r2 import get_r2_client
from supabase import create_client, Client


MATCH_RADIUS_ARCSEC = 0.2

def fetch_objects(client: Client, observation: str) -> list[dict]:
    """Fetch all targets for an observation (``target_id`` key, ``target_name``,
    position), paginating past the 1000-row limit."""
    fields = 'target_id, target_name, observation, ra, dec'
    page_size = 1000
    all_data = []
    offset = 0
    while True:
        resp = (
            client.table('targets')
            .select(fields)
            .eq('observation', observation)
            .order('target_id')
            .range(offset, offset + page_size - 1)
            .execute()
        )
        all_data.extend(resp.data)
        if len(resp.data) < page_size:
            break
        offset += page_size
    return all_data


def fetch_comments(client: Client, target_ids: list[int]) -> list[dict]:
    """Fetch all comments linked to the given target keys (comments.target_id)."""
    if not target_ids:
        return []
    all_comments = []
    batch_size = 500
    for i in range(0, len(target_ids), batch_size):
        batch = target_ids[i:i + batch_size]
        resp = (
            client.table('comments')
            .select('id, target_id, user_id, content, created_at, edited_at, is_deleted')
            .in_('target_id', batch)
            .execute()
        )
        all_comments.extend(resp.data)
    return all_comments


def crossmatch(old_objects: list[dict], new_objects: list[dict], radius_arcsec: float):
    """
    Cross-match old objects to new objects by RA/Dec.

    Uses search_around_sky to find ALL matches within the radius,
    handling both 1:N (split) and N:1 (merge) cases.

    Returns:
        matches: list of (old_obj, new_obj, sep_arcsec) tuples
        unmatched_old: list of old objects with no new match
        unmatched_new: list of new objects with no old match
    """
    if not old_objects or not new_objects:
        return [], old_objects, new_objects

    old_coords = SkyCoord(
        ra=[o['ra'] for o in old_objects] * u.deg,
        dec=[o['dec'] for o in old_objects] * u.deg,
    )
    new_coords = SkyCoord(
        ra=[o['ra'] for o in new_objects] * u.deg,
        dec=[o['dec'] for o in new_objects] * u.deg,
    )

    # Find all pairs within the radius
    # Module-level function: idx1 → old_coords, idx2 → new_coords
    old_idx, new_idx, sep2d, _ = search_around_sky(
        old_coords, new_coords, radius_arcsec * u.arcsec,
    )

    matches = []
    matched_old_idx = set()
    matched_new_idx = set()

    for i, j, sep in zip(old_idx, new_idx, sep2d.arcsec):
        matches.append((old_objects[int(i)], new_objects[int(j)], float(sep)))
        matched_old_idx.add(int(i))
        matched_new_idx.add(int(j))

    unmatched_old = [o for i, o in enumerate(old_objects) if i not in matched_old_idx]
    unmatched_new = [o for i, o in enumerate(new_objects) if i not in matched_new_idx]

    return matches, unmatched_old, unmatched_new


def run_migration(
    client: Client,
    old_obs_list: list[str],
    new_obs_list: list[str],
    *,
    dry_run: bool = True,
    match_radius: float = MATCH_RADIUS_ARCSEC,
):
    # ── Fetch objects ──
    all_old_objects = []
    for obs in old_obs_list:
        print(f"Fetching old objects (observation = '{obs}')...")
        objs = fetch_objects(client, obs)
        print(f"  Found {len(objs)} objects")
        all_old_objects.extend(objs)

    all_new_objects = []
    for obs in new_obs_list:
        print(f"Fetching new objects (observation = '{obs}')...")
        objs = fetch_objects(client, obs)
        print(f"  Found {len(objs)} objects")
        all_new_objects.extend(objs)

    if not all_old_objects:
        print("\nNo old objects found — nothing to migrate.")
        return
    if not all_new_objects:
        print("\nNo new objects found — deploy new observations first.")
        return

    # ── Cross-match ──
    print(f"\nCross-matching (radius = {match_radius}\")")
    matches, unmatched_old, unmatched_new = crossmatch(
        all_old_objects, all_new_objects, match_radius,
    )
    print(f"  Pairs matched:  {len(matches)}")
    print(f"  Unmatched old:  {len(unmatched_old)}")
    print(f"  Unmatched new:  {len(unmatched_new)}")

    # ── Merge statistics ──
    # Group matches by new target name to detect N:1 merges
    new_to_old: dict[str, list[tuple[dict, float]]] = defaultdict(list)
    for old_obj, new_obj, sep in matches:
        new_to_old[new_obj['target_name']].append((old_obj, sep))

    n_one_to_one = sum(1 for v in new_to_old.values() if len(v) == 1)
    n_many_to_one = sum(1 for v in new_to_old.values() if len(v) > 1)
    max_merge = max((len(v) for v in new_to_old.values()), default=0)

    print(f"\n  Unique new objects matched: {len(new_to_old)}")
    print(f"    1:1 matches: {n_one_to_one}")
    print(f"    N:1 merges:  {n_many_to_one} (max {max_merge} old → 1 new)")

    # ── Check for comments ──
    old_target_ids = [o['target_id'] for o in all_old_objects]
    old_comments = fetch_comments(client, old_target_ids)

    # old target_id -> new target_id (for N:1, multiple old keys map to one new key)
    id_remap: dict[int, int] = {}
    for old_obj, new_obj, sep in matches:
        id_remap[old_obj['target_id']] = new_obj['target_id']

    if old_comments:
        print(f"\n  Comments on old objects: {len(old_comments)}")
        remappable = [c for c in old_comments if c['target_id'] in id_remap]
        orphaned = [c for c in old_comments if c['target_id'] not in id_remap]
        print(f"    Can remap to new objects: {len(remappable)}")
        if orphaned:
            print(f"    Orphaned (old object unmatched): {len(orphaned)}")
    else:
        print(f"\n  Comments on old objects: 0")

    # ── Apply ──
    if dry_run:
        print(f"\n{'='*50}")
        print("DRY RUN — no changes made")
        print(f"{'='*50}")
        return

    remappable_comments = [c for c in old_comments if c['target_id'] in id_remap] if old_comments else []

    if not remappable_comments:
        print("\nNothing to remap.")
        return

    # Confirm
    resp = input(f"\nRemap {len(remappable_comments)} comments? [y/N]: ")
    if resp.lower() != 'y':
        print("Aborted.")
        return

    remapped = 0
    for comment in remappable_comments:
        new_target_id = id_remap.get(comment['target_id'])
        if new_target_id is None:
            continue
        try:
            client.table('comments').update(
                {'target_id': new_target_id}
            ).eq('id', comment['id']).execute()
            remapped += 1
        except Exception as e:
            print(f"  Error remapping comment {comment['id']}: {e}")

    print(f"  Remapped {remapped} comments")

    print("\nMigration complete.")


def list_r2_keys(r2_client, bucket: str, prefix: str) -> list[str]:
    """List all object keys under a prefix in R2."""
    keys = []
    continuation_token = None
    while True:
        kwargs = {'Bucket': bucket, 'Prefix': prefix}
        if continuation_token:
            kwargs['ContinuationToken'] = continuation_token
        resp = r2_client.list_objects_v2(**kwargs)
        for obj in resp.get('Contents', []):
            keys.append(obj['Key'])
        if not resp.get('IsTruncated'):
            break
        continuation_token = resp['NextContinuationToken']
    return keys


def delete_r2_keys(r2_client, bucket: str, keys: list[str]) -> int:
    """Delete keys from R2 in batches of 1000 (S3 API limit)."""
    deleted = 0
    batch_size = 1000
    for i in range(0, len(keys), batch_size):
        batch = keys[i:i + batch_size]
        r2_client.delete_objects(
            Bucket=bucket,
            Delete={'Objects': [{'Key': k} for k in batch]},
        )
        deleted += len(batch)
    return deleted


def run_delete(
    client: Client,
    config: dict,
    old_obs_list: list[str],
):
    """Delete old observation data after migration is verified."""
    r2_client = get_r2_client(config)
    bucket = config['r2']['bucket_name']

    for old_obs in old_obs_list:
        print(f"\nPreparing to delete old observation: {old_obs}")

        old_objects = fetch_objects(client, old_obs)

        print(f"  Objects: {len(old_objects)}")

        # Check for remaining comments
        old_target_ids = [o['target_id'] for o in old_objects]
        comments = fetch_comments(client, old_target_ids)
        if comments:
            print(f"  WARNING: {len(comments)} comments still linked to old objects.")
            print("  These will be CASCADE deleted with the objects.")
            resp = input("  Continue? [y/N]: ")
            if resp.lower() != 'y':
                print(f"  Skipping {old_obs}.")
                continue

        # Inventory R2 files
        r2_prefixes = [f'spectra/{old_obs}/', f'rgb/{old_obs}/', f'sed/{old_obs}/']
        all_r2_keys = []
        for prefix in r2_prefixes:
            keys = list_r2_keys(r2_client, bucket, prefix)
            if keys:
                print(f"  R2 {prefix}: {len(keys)} files")
                all_r2_keys.extend(keys)

        target_names = [o['target_name'] for o in old_objects]
        print(f"\n  Will delete:")
        print(f"    {len(old_objects)} objects (+ cascade: comments, audit log)")
        print(f"    Associated spectra")
        print(f"    Shutters for '{old_obs}'")
        print(f"    Observation record '{old_obs}'")
        if all_r2_keys:
            print(f"    {len(all_r2_keys)} R2 files")

        resp = input(f"\n  Type '{old_obs}' to confirm deletion: ")
        if resp != old_obs:
            print(f"  Skipping {old_obs}.")
            continue

        # Delete in dependency order
        print("  Deleting...")

        batch_size = 500
        for i in range(0, len(target_names), batch_size):
            batch = target_names[i:i + batch_size]
            client.table('spectra').delete().in_('target_name', batch).execute()
        print(f"    Deleted spectra")

        client.table('shutters').delete().eq('observation', old_obs).execute()
        print(f"    Deleted shutters")

        for i in range(0, len(target_names), batch_size):
            batch = target_names[i:i + batch_size]
            client.table('targets').delete().in_('target_name', batch).execute()
        print(f"    Deleted {len(target_names)} targets")

        client.table('observations').delete().eq('observation', old_obs).execute()
        print(f"    Deleted observation '{old_obs}'")

        if all_r2_keys:
            print(f"    Deleting {len(all_r2_keys)} R2 files...")
            deleted = delete_r2_keys(r2_client, bucket, all_r2_keys)
            print(f"    Deleted {deleted} R2 files")

    # Refresh caches once at the end
    try:
        client.rpc('refresh_filter_options').execute()
        client.rpc('refresh_programs_overview').execute()
        print("\n  Refreshed materialized views")
    except Exception as e:
        print(f"\n  Warning: Failed to refresh views: {e}")

    print("\nDeletion complete.")


def main():
    parser = argparse.ArgumentParser(
        description='Move target comments between redefined observations.',
    )
    parser.add_argument(
        '--old-obs',
        required=True,
        help='Comma-separated old observation names',
    )
    parser.add_argument(
        '--new-obs',
        required=True,
        help='Comma-separated new observation names',
    )
    parser.add_argument(
        '--dry-run',
        action='store_true',
        help='Show stats and migration plan without making changes',
    )
    parser.add_argument(
        '--delete-old',
        action='store_true',
        help='Delete old observation data (run after verifying migration)',
    )
    parser.add_argument(
        '--match-radius',
        type=float,
        default=MATCH_RADIUS_ARCSEC,
        help=f'Cross-match radius in arcseconds (default: {MATCH_RADIUS_ARCSEC})',
    )
    args = parser.parse_args()

    old_obs_list = [s.strip() for s in args.old_obs.split(',')]
    new_obs_list = [s.strip() for s in args.new_obs.split(',')]
    config = load_deploy_config()

    client = create_client(
        config['supabase']['url'],
        config['supabase']['service_role_key'],
    )

    if args.delete_old:
        run_delete(client, config, old_obs_list)
    else:
        run_migration(
            client,
            old_obs_list,
            new_obs_list,
            dry_run=args.dry_run,
            match_radius=args.match_radius,
        )


if __name__ == '__main__':
    main()
