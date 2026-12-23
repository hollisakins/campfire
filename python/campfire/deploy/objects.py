"""
Objects table rebuild via position cross-matching.

Clusters targets within ~0.2 arcsec using friends-of-friends and populates
the objects table with aggregate properties. Designed for per-field
wipe-and-rebuild — the objects table carries no user-editable state.

The clustering algorithm uses astropy's search_around_sky for vectorized
pair-finding and a Union-Find structure for connected components.
"""

from collections import defaultdict
from datetime import datetime, timezone

from astropy.coordinates import SkyCoord, search_around_sky
import astropy.units as u
import numpy as np
from supabase import Client

from campfire.deploy.registry import _iter_rows


MATCH_RADIUS_ARCSEC = 0.2
BATCH_SIZE = 500


# ---------------------------------------------------------------------------
# Union-Find for friends-of-friends clustering
# ---------------------------------------------------------------------------

class UnionFind:
    """Disjoint set with path compression and union by rank."""

    def __init__(self, n: int):
        self.parent = list(range(n))
        self.rank = [0] * n

    def find(self, x: int) -> int:
        while self.parent[x] != x:
            self.parent[x] = self.parent[self.parent[x]]
            x = self.parent[x]
        return x

    def union(self, a: int, b: int) -> None:
        ra, rb = self.find(a), self.find(b)
        if ra == rb:
            return
        if self.rank[ra] < self.rank[rb]:
            ra, rb = rb, ra
        self.parent[rb] = ra
        if self.rank[ra] == self.rank[rb]:
            self.rank[ra] += 1


# ---------------------------------------------------------------------------
# IAU coordinate name
# ---------------------------------------------------------------------------

def generate_iau_name(ra_deg: float, dec_deg: float) -> str:
    """Generate IAU-style name: JHHMMSS.ss+DDMMSS.s from centroid coords."""
    coord = SkyCoord(ra=ra_deg, dec=dec_deg, unit='deg')

    ra_h = coord.ra.hms
    ra_str = f"{int(ra_h.h):02d}{int(ra_h.m):02d}{ra_h.s:05.2f}"

    dec_d = coord.dec.dms
    sign = '+' if dec_deg >= 0 else '-'
    dec_str = f"{int(abs(dec_d.d)):02d}{int(abs(dec_d.m)):02d}{abs(dec_d.s):04.1f}"

    return f"J{ra_str}{sign}{dec_str}"


# ---------------------------------------------------------------------------
# Data fetching (Supabase client)
# ---------------------------------------------------------------------------

def fetch_field_targets(client: Client, field: str) -> list[dict]:
    """Fetch all targets for a field, with pagination."""
    fields = (
        'target_id, target_name, ra, dec, field, program_slug, observation, '
        'max_snr, max_exposure_time, '
        'object_id'  # Phase C: needed for reconcile's membership matching
    )
    all_targets = []
    page_size = 1000
    offset = 0

    while True:
        resp = (
            client.table('targets')
            .select(fields)
            .eq('field', field)
            .order('target_id')
            .range(offset, offset + page_size - 1)
            .execute()
        )
        all_targets.extend(resp.data)
        if len(resp.data) < page_size:
            break
        offset += page_size

    return all_targets


def fetch_spectra_metadata(
    client: Client,
    target_names: list[str],
) -> dict[str, list[dict]]:
    """Fetch grating, S/N, exposure_time for spectra belonging to the given targets.

    Queries spectra directly by target name in batches to avoid both
    PostgREST FK embedding timeouts and URI-length limits.

    ``target_names`` are ``targets.target_name`` values, since
    ``spectra.target_name`` is a TEXT FK to that column (not to
    ``targets.target_id``). The result is keyed by target name.
    """
    select = 'target_name, grating, signal_to_noise, exposure_time'
    result: dict[str, list[dict]] = defaultdict(list)
    batch_size = 200
    page_size = 1000

    for i in range(0, len(target_names), batch_size):
        batch = target_names[i : i + batch_size]
        offset = 0
        while True:
            resp = (
                client.table('spectra')
                .select(select)
                .in_('target_name', batch)
                .order('spectrum_id')
                .range(offset, offset + page_size - 1)
                .execute()
            )
            rows = resp.data or []
            for row in rows:
                result[row['target_name']].append(row)
            if len(rows) < page_size:
                break
            offset += page_size

    return dict(result)


def fetch_distinct_fields(client: Client) -> list[str]:
    """Fetch all distinct field values from the materialized filter options.

    Through ``get_filter_options``: a session has no grant on the matview
    itself (its observations are every program's), and the fields the
    function returns do not depend on the programs passed."""
    resp = client.rpc('get_filter_options', {'p_program_slugs': []}).execute()
    rows = resp.data if isinstance(resp.data, list) else [resp.data]
    return sorted((rows[0] or {}).get('fields') or []) if rows else []


# ---------------------------------------------------------------------------
# Cross-matching
# ---------------------------------------------------------------------------

def cluster_targets(
    targets: list[dict],
    radius_arcsec: float,
) -> list[list[int]]:
    """
    Friends-of-friends clustering on target positions.

    Returns list of groups, where each group is a list of indices into targets.
    """
    if not targets:
        return []

    coords = SkyCoord(
        ra=[t['ra'] for t in targets] * u.deg,
        dec=[t['dec'] for t in targets] * u.deg,
    )

    idx1, idx2, _, _ = search_around_sky(
        coords, coords, radius_arcsec * u.arcsec,
    )

    uf = UnionFind(len(targets))
    for i, j in zip(idx1, idx2):
        i_int, j_int = int(i), int(j)
        if i_int != j_int:
            uf.union(i_int, j_int)

    groups: dict[int, list[int]] = defaultdict(list)
    for i in range(len(targets)):
        groups[uf.find(i)].append(i)

    return list(groups.values())


def build_objects(
    targets: list[dict],
    groups: list[list[int]],
    spectra_map: dict[str, list[dict]],
) -> list[dict]:
    """Build object records from clustered targets."""
    objects = []

    for indices in groups:
        members = [targets[i] for i in indices]

        # Centroid
        ra_centroid = float(np.mean([m['ra'] for m in members]))
        dec_centroid = float(np.mean([m['dec'] for m in members]))

        # IAU name
        object_name = generate_iau_name(ra_centroid, dec_centroid)

        # Field (uniform within a rebuild)
        field = members[0]['field']

        # Aggregate spectra info
        all_gratings = set()
        total_spectra = 0
        for m in members:
            spec_rows = spectra_map.get(m['target_name'], [])
            total_spectra += len(spec_rows)
            for s in spec_rows:
                all_gratings.add(s['grating'])

        all_snr = [
            s['signal_to_noise']
            for m in members
            for s in spectra_map.get(m['target_name'], [])
            if s.get('signal_to_noise') is not None
        ]
        all_exp = [
            s['exposure_time']
            for m in members
            for s in spectra_map.get(m['target_name'], [])
            if s.get('exposure_time') is not None
        ]

        obj = {
            'object_name': object_name,
            'field': field,
            'ra': ra_centroid,
            'dec': dec_centroid,
            'n_targets': len(members),
            'n_spectra': total_spectra,
            'programs': sorted(set(m['program_slug'] for m in members)),
            'gratings': sorted(all_gratings),
            'observations': sorted(set(m['observation'] for m in members)),
            'max_snr': max(all_snr) if all_snr else None,
            'max_exposure_time': max(all_exp) if all_exp else None,
            '_member_target_ids': [m['target_id'] for m in members],
        }
        objects.append(obj)

    # Handle object_name collisions (rare: two groups with same centroid name)
    seen: dict[str, int] = {}
    for obj in objects:
        name = obj['object_name']
        if name in seen:
            seen[name] += 1
            obj['object_name'] = f"{name}_{seen[name]}"
        else:
            seen[name] = 0

    return objects


# ---------------------------------------------------------------------------
# Database operations
# ---------------------------------------------------------------------------

def _clear_field_objects(client: Client, field: str) -> None:
    """Null target FKs and delete objects for a field, in batches.

    Large fields (e.g. COSMOS with ~10k targets) exceed Supabase's
    statement timeout when updated in a single call.  We fetch small
    batches of IDs and update/delete them individually to stay within
    the timeout.
    """
    # 1. Batch-null the target FK references
    while True:
        resp = (
            client.table('targets')
            .select('target_id')
            .eq('field', field)
            .not_.is_('object_id', 'null')
            .order('target_id')
            .limit(BATCH_SIZE)
            .execute()
        )
        if not resp.data:
            break
        ids = [row['target_id'] for row in resp.data]
        client.table('targets').update(
            {'object_id': None},
        ).in_('target_id', ids).execute()

    # 2. Batch-delete objects (ON DELETE SET NULL cascades to
    #    object_list_members, so large deletes can also time out)
    while True:
        resp = (
            client.table('objects')
            .select('object_id')
            .eq('field', field)
            .order('object_id')
            .limit(BATCH_SIZE)
            .execute()
        )
        if not resp.data:
            break
        ids = [row['object_id'] for row in resp.data]
        client.table('objects').delete().in_('object_id', ids).execute()


def _insert_objects(
    client: Client,
    objects: list[dict],
) -> dict[str, int]:
    """Batch-insert objects, return mapping of object_name -> object_id."""
    object_name_to_id: dict[str, int] = {}
    now = datetime.now(timezone.utc).isoformat()

    for i in range(0, len(objects), BATCH_SIZE):
        batch = objects[i:i + BATCH_SIZE]
        records = [
            {
                'object_name': obj['object_name'],
                'field': obj['field'],
                'ra': obj['ra'],
                'dec': obj['dec'],
                'n_targets': obj['n_targets'],
                'n_spectra': obj['n_spectra'],
                'programs': obj['programs'],
                'gratings': obj['gratings'],
                'observations': obj['observations'],
                'max_snr': obj['max_snr'],
                'max_exposure_time': obj['max_exposure_time'],
                'updated_at': now,
            }
            for obj in batch
        ]
        resp = client.table('objects').insert(records).execute()
        for row in resp.data:
            object_name_to_id[row['object_name']] = row['object_id']

    return object_name_to_id


def _set_target_fks(
    client: Client,
    objects: list[dict],
    object_name_to_id: dict[str, int],
) -> int:
    """Set object_id FK on targets via a server-side RPC for bulk efficiency.

    Sends all (target_id, object_id) key pairs to a Postgres function
    that performs the UPDATE in a single transaction, avoiding per-object
    HTTP round-trips.
    """
    pairs = []
    for obj in objects:
        object_id = object_name_to_id[obj['object_name']]
        for tid in obj['_member_target_ids']:
            pairs.append({'target_id': tid, 'object_id': object_id})

    if not pairs:
        return 0

    now = datetime.now(timezone.utc).isoformat()
    total = 0
    for i in range(0, len(pairs), BATCH_SIZE):
        batch = pairs[i:i + BATCH_SIZE]
        client.rpc('bulk_set_target_object_fks', {
            'p_pairs': batch,
            'p_updated_at': now,
        }).execute()
        total += len(batch)

    return total


def _relink_list_members(client: Client, field: str) -> dict:
    """Re-link object_list_members.object_id after object rebuild.

    List members are keyed by (ra, dec) which survive rebuilds. This
    updates the object_id FK by spatial cross-matching against the
    newly created objects (within 0.3 arcsec tolerance).

    Returns dict with keys: relinked, orphaned, orphaned_details.
    """
    resp = client.rpc('relink_list_members_for_field', {
        'p_field': field,
    }).execute()
    if isinstance(resp.data, dict):
        return resp.data
    return {'relinked': 0, 'orphaned': 0, 'orphaned_details': []}


def _relink_photometry(client: Client, field: str) -> dict:
    """Re-link catalog_matches.object_id after object rebuild.

    Photometry rows are keyed by (ra, dec) which survive rebuilds. This
    updates the object_id FK by spatial cross-matching against the
    newly created objects (within 0.3 arcsec tolerance).

    Returns dict with keys: relinked, orphaned.
    """
    resp = client.rpc('relink_photometry_for_field', {
        'p_field': field,
    }).execute()
    if isinstance(resp.data, dict):
        return resp.data
    return {'relinked': 0, 'orphaned': 0}


def _sync_photometry(client: Client, field: str) -> int:
    """Sync photo_z and has_photometry from catalog_matches to objects."""
    resp = client.rpc('sync_photometry_to_objects', {
        'p_field': field,
    }).execute()
    return resp.data if isinstance(resp.data, int) else 0


def _save_comment_coords(client: Client, field: str) -> list[dict]:
    """Save (comment_id, ra, dec) for object-level comments before clear.

    Comments don't carry their own coordinates, so we capture them from
    the objects they're attached to before those objects are deleted.
    Deleted comments are included: one can be restored, to its object.
    """
    # 1. Fetch objects in this field. Paged: one request stops at the server's
    # row cap, and a comment past it would lose its object for good.
    obj_coords = {
        row['object_id']: (row['ra'], row['dec'])
        for row in _iter_rows(client, 'objects', 'object_id, ra, dec',
                              order_by='object_id', filters={'field': field})
    }
    obj_ids = list(obj_coords.keys())

    # 2. Fetch object-level comments on those objects
    all_comments = []
    for i in range(0, len(obj_ids), BATCH_SIZE):
        batch = obj_ids[i:i + BATCH_SIZE]
        resp = (
            client.table('comments')
            .select('id, object_id')
            .in_('object_id', batch)
            .is_('target_id', 'null')
            .execute()
        )
        all_comments.extend(resp.data or [])

    # 3. Join to get coordinates
    return [
        {
            'comment_id': c['id'],
            'ra': obj_coords[c['object_id']][0],
            'dec': obj_coords[c['object_id']][1],
        }
        for c in all_comments
        if c['object_id'] in obj_coords
    ]


def _relink_comments(
    client: Client,
    orphan_coords: list[dict],
    objects: list[dict],
    object_name_to_id: dict[str, int],
) -> dict:
    """Re-link orphaned object-level comments to new objects by position.

    After a wipe-and-rebuild, object-level comments have object_id = NULL.
    This matches each comment's saved (ra, dec) to the nearest new object
    within 0.3 arcsec tolerance and restores the FK.
    """
    if not orphan_coords:
        return {'relinked': 0, 'orphaned': 0}

    if not objects:
        # No new objects — soft-delete all orphaned comments
        all_ids = [cc['comment_id'] for cc in orphan_coords]
        for i in range(0, len(all_ids), BATCH_SIZE):
            batch = all_ids[i:i + BATCH_SIZE]
            client.table('comments').update(
                {'is_deleted': True}
            ).in_('id', batch).execute()
        return {'relinked': 0, 'orphaned': len(orphan_coords)}

    # Build arrays of new object positions
    new_ra = np.array([o['ra'] for o in objects])
    new_dec = np.array([o['dec'] for o in objects])
    new_db_ids = [object_name_to_id[o['object_name']] for o in objects]
    tolerance_deg = 0.3 / 3600.0

    # Match each comment to nearest new object
    updates: dict[int, list[int]] = {}  # new_object_db_id -> [comment_ids]
    orphaned_ids: list[int] = []

    for cc in orphan_coords:
        cos_dec = np.cos(np.radians(cc['dec']))
        dists = np.sqrt(
            ((cc['ra'] - new_ra) * cos_dec) ** 2 +
            (cc['dec'] - new_dec) ** 2
        )
        best_idx = int(np.argmin(dists))
        if dists[best_idx] < tolerance_deg:
            db_id = new_db_ids[best_idx]
            updates.setdefault(db_id, []).append(cc['comment_id'])
        else:
            orphaned_ids.append(cc['comment_id'])

    # Batch-update matched comments
    n_relinked = 0
    for new_obj_id, comment_ids in updates.items():
        for i in range(0, len(comment_ids), BATCH_SIZE):
            batch = comment_ids[i:i + BATCH_SIZE]
            client.table('comments').update(
                {'object_id': new_obj_id}
            ).in_('id', batch).execute()
            n_relinked += len(batch)

    # Soft-delete unmatched comments — they'd be invisible via RLS
    # with both FKs NULL, so mark them deleted rather than leaving limbo
    for i in range(0, len(orphaned_ids), BATCH_SIZE):
        batch = orphaned_ids[i:i + BATCH_SIZE]
        client.table('comments').update(
            {'is_deleted': True}
        ).in_('id', batch).execute()

    return {'relinked': n_relinked, 'orphaned': len(orphaned_ids)}


# ---------------------------------------------------------------------------
# Reporting
# ---------------------------------------------------------------------------

def print_rebuild_summary(objects: list[dict], targets: list[dict]) -> None:
    """Print cross-match summary statistics."""
    n_objects = len(objects)
    n_targets = len(targets)
    multi = [o for o in objects if o['n_targets'] > 1]
    n_multi = len(multi)

    print(f"\n{'='*60}")
    print(f"Cross-match summary")
    print(f"{'='*60}")
    print(f"  Total targets:          {n_targets}")
    print(f"  Total objects:          {n_objects}")
    print(f"  Singletons:             {n_objects - n_multi}")
    print(f"  Multi-target objects:   {n_multi}")

    if multi:
        sizes = [o['n_targets'] for o in multi]
        print(f"  Max group size:         {max(sizes)}")
        print(f"  Mean group size:        {np.mean(sizes):.1f}")

        print(f"\n  Multi-target objects:")
        for obj in sorted(multi, key=lambda o: -o['n_targets']):
            programs = ', '.join(obj['programs'])
            print(f"    {obj['object_name']}: {obj['n_targets']} targets ({programs})")

    print()


# ---------------------------------------------------------------------------
# Orchestrator
# ---------------------------------------------------------------------------

def rebuild_field_objects(
    client: Client,
    field: str,
    *,
    radius: float = MATCH_RADIUS_ARCSEC,
    dry_run: bool = False,
) -> tuple[int, int]:
    """
    Rebuild the objects table for a single field.

    Wipes existing objects for the field and rebuilds from scratch
    using friends-of-friends clustering on target positions.

    Args:
        client: Supabase client (service role)
        field: Field name to rebuild
        radius: Cross-match radius in arcseconds
        dry_run: Print stats without writing

    Returns:
        Tuple of (n_objects, n_multi_target)
    """
    # Fetch data
    print(f"  Fetching targets for field '{field}'...")
    targets = fetch_field_targets(client, field)
    print(f"    {len(targets)} targets")

    if not targets:
        print(f"  No targets in field '{field}'. Nothing to do.")
        return 0, 0

    print(f"  Fetching spectra metadata...")
    target_names = [t['target_name'] for t in targets]
    spectra_map = fetch_spectra_metadata(client, target_names)
    n_spectra = sum(len(v) for v in spectra_map.values())
    print(f"    {n_spectra} spectra for {len(spectra_map)} targets")

    # Cross-match
    print(f"  Clustering with radius={radius}\"...")
    groups = cluster_targets(targets, radius)

    # Build objects
    objects = build_objects(targets, groups, spectra_map)
    multi = [o for o in objects if o['n_targets'] > 1]

    if dry_run:
        print_rebuild_summary(objects, targets)
        return len(objects), len(multi)

    # Write to database
    print(f"  Saving object comment coordinates...")
    orphan_coords = _save_comment_coords(client, field)
    if orphan_coords:
        print(f"    {len(orphan_coords)} object-level comments to preserve")

    print(f"  Clearing existing objects for field '{field}'...")
    _clear_field_objects(client, field)

    print(f"  Inserting {len(objects)} objects...")
    object_name_to_id = _insert_objects(client, objects)

    print(f"  Setting target FK references...")
    n_fks = _set_target_fks(client, objects, object_name_to_id)
    print(f"    Updated {n_fks} targets")

    # Targets are now relinked, so search_text resolves member target names /
    # programs / observations. The reconcile path does this in-RPC (step 6 of
    # apply_object_reconciliation); the rebuild escape hatch calls it explicitly.
    print(f"  Refreshing object search_text...")
    client.rpc('recompute_object_search_text', {
        'p_object_ids': list(object_name_to_id.values()),
    }).execute()

    print(f"  Re-linking list member FKs...")
    relink_result = _relink_list_members(client, field)
    n_relinked = relink_result.get('relinked', 0)
    n_orphaned = relink_result.get('orphaned', 0)
    if n_relinked:
        print(f"    Re-linked {n_relinked} list members")
    if n_orphaned:
        print(f"    WARNING: {n_orphaned} orphaned list members (no object within 0.3\"):")
        for detail in relink_result.get('orphaned_details', []):
            print(f"      - List \"{detail['list_name']}\": "
                  f"RA={detail['ra']:.6f}, Dec={detail['dec']:.6f}")

    if orphan_coords:
        print(f"  Re-linking object comments...")
        comment_result = _relink_comments(
            client, orphan_coords, objects, object_name_to_id,
        )
        if comment_result['relinked']:
            print(f"    Re-linked {comment_result['relinked']} object comments")
        if comment_result['orphaned']:
            print(f"    WARNING: {comment_result['orphaned']} orphaned object comments")

    print(f"  Re-linking photometry FKs...")
    phot_result = _relink_photometry(client, field)
    n_phot_relinked = phot_result.get('relinked', 0)
    n_phot_orphaned = phot_result.get('orphaned', 0)
    if n_phot_relinked:
        print(f"    Re-linked {n_phot_relinked} photometry rows")
    if n_phot_orphaned:
        print(f"    WARNING: {n_phot_orphaned} orphaned photometry rows")

    if n_phot_relinked:
        print(f"  Syncing photometry to objects...")
        n_synced = _sync_photometry(client, field)
        print(f"    Updated {n_synced} objects")

    print_rebuild_summary(objects, targets)

    return len(objects), len(multi)
