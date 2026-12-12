"""
Persistent-objects reconciliation (Phase C of the objects migration).

Replaces the wipe-and-rebuild path (`objects.rebuild_field_objects`) with an
incremental reconciler that preserves inspection state, comments, list
membership, and photometry across deploys. The legacy rebuild remains as an
escape hatch (`campfire deploy objects rebuild --force`).

The matching algorithm is membership-based: each existing object's previous
member targets are followed into the new FoF clusters. Position matching is
used only as a fallback to "revive" inactive objects when a new cluster
appears at a previously-occupied sky position.

Splits/merges are detected, surfaced to the operator, and applied via an
id-reuse strategy: the inheriting daughter (split) or surviving parent
(merge) keeps its existing objects.object_id key, so its inspection state, comments,
list memberships, and photometry stay attached without any per-row migration.
The other daughters/losers are inserted as new objects (split) or
soft-deleted with associated state migrated to the survivor (merge).

"""

from __future__ import annotations

import sys
from collections import defaultdict
from dataclasses import dataclass, field as dc_field
from datetime import datetime, timezone
from typing import Iterable

import click
import numpy as np
from astropy.coordinates import SkyCoord
import astropy.units as u
from supabase import Client

from campfire.deploy.objects import (
    BATCH_SIZE,
    cluster_targets,
    fetch_field_targets,
    fetch_spectra_metadata,
    generate_iau_name,
)


POSITION_MATCH_RADIUS_ARCSEC = 0.3
DEFAULT_FOF_RADIUS_ARCSEC = 0.2


# ---------------------------------------------------------------------------
# Proposals
# ---------------------------------------------------------------------------


@dataclass
class ClusterAggregates:
    """Aggregates computed from a cluster's member targets and spectra."""
    object_name: str  # IAU name from centroid
    ra: float
    dec: float
    n_targets: int
    n_spectra: int
    programs: list[str]
    gratings: list[str]
    observations: list[str]
    max_snr: float | None
    max_exposure_time: float | None
    member_target_ids: list[int]   # targets.target_id keys
    member_target_names: set[str]


@dataclass
class Update:
    """A 1:1 match: cluster updates an existing object in place."""
    cluster_idx: int
    object: dict
    aggregates: ClusterAggregates


@dataclass
class Insert:
    """A new cluster with no existing-object link — insert a new row."""
    cluster_idx: int
    aggregates: ClusterAggregates


@dataclass
class Revival:
    """A new cluster matched to an inactive object by position. Reactivate the orphan."""
    cluster_idx: int
    object: dict  # the inactive object being revived
    aggregates: ClusterAggregates


@dataclass
class Split:
    """An existing object's members went to multiple clusters."""
    object: dict
    daughters: list[ClusterAggregates]  # one per cluster
    daughter_cluster_indices: list[int]
    inheritor_index: int  # index into daughters of the inheriting daughter


@dataclass
class Merge:
    """A cluster's members came from multiple existing objects."""
    cluster_idx: int
    aggregates: ClusterAggregates
    survivor: dict
    losers: list[dict]


@dataclass
class Orphan:
    """An existing active object lost all its members. Soft-delete."""
    object: dict


@dataclass
class Rename:
    """An object that ends this reconcile inactive (already inactive and
    unmatched, or an orphan being soft-deleted) holds an IAU name that a live
    object is about to take. The inactive holder gets a ``_N`` suffix so the
    live object keeps the clean coordinate name."""
    object: dict
    new_object_name: str


@dataclass
class ComplexOverlap:
    """A cluster that is simultaneously a split-daughter and a merge-sink.

    Topologically ambiguous: the cluster inherits (part of) one object via a
    split while also absorbing (all or part of) one or more additional objects
    via a merge. An id-reuse policy that favors one model silently drops data
    from the other, so these cases must be resolved by the operator.
    """
    cluster_idx: int
    aggregates: ClusterAggregates
    # Object whose members were split across this cluster and others.
    split_source: dict
    # Other sibling cluster indices from the same split.
    split_sibling_cluster_indices: list[int]
    # Additional existing objects whose members landed in this cluster.
    merge_sources: list[dict]


@dataclass
class Proposals:
    updates: list[Update] = dc_field(default_factory=list)
    inserts: list[Insert] = dc_field(default_factory=list)
    revivals: list[Revival] = dc_field(default_factory=list)
    splits: list[Split] = dc_field(default_factory=list)
    merges: list[Merge] = dc_field(default_factory=list)
    orphans: list[Orphan] = dc_field(default_factory=list)
    complex_overlaps: list[ComplexOverlap] = dc_field(default_factory=list)
    renames: list[Rename] = dc_field(default_factory=list)
    # No-op 1:1 matches: cluster and existing object have identical aggregates
    # (membership and aggregates unchanged). Skipped in apply_proposals to avoid bumping
    # updated_at on every row (which would bloat incremental sync cursors).
    unchanged: int = 0


# ---------------------------------------------------------------------------
# Data fetch
# ---------------------------------------------------------------------------


def fetch_existing_objects(
    client: Client, field: str
) -> tuple[list[dict], dict[int, set[str]], dict[int, set[int]]]:
    """Fetch existing objects in the field with their current member targets.

    Returns:
        (objects, member_names_by_object_id, member_ids_by_object_id)

        - `objects`: list of dicts (active + inactive), with full inspection
          state needed for split/merge tiebreaks.
        - `member_names_by_object_id`: {object_id: set of target names}
        - `member_ids_by_object_id`: {object_id: set of target_id keys}
    """
    objects: list[dict] = []
    page_size = 1000
    offset = 0
    select = (
        'object_id, object_name, field, ra, dec, is_active, '
        'redshift_quality, last_inspected_at, '
        'redshift_inspected, redshift_auto, last_inspected_by, '
        'last_data_change_at, version, '
        # Aggregate columns — used by classify() to detect no-op 1:1 matches
        # and skip redundant updates (avoids bumping updated_at on every row).
        'n_targets, n_spectra, programs, gratings, observations, '
        'max_snr, max_exposure_time'
    )
    while True:
        resp = (
            client.table('objects')
            .select(select)
            .eq('field', field)
            .order('object_id')
            .range(offset, offset + page_size - 1)
            .execute()
        )
        objects.extend(resp.data or [])
        if len(resp.data or []) < page_size:
            break
        offset += page_size

    # Fetch all targets in field to build the membership reverse-index.
    # targets.object_id is the integer key of the target's object.
    member_names: dict[int, set[str]] = defaultdict(set)
    member_ids: dict[int, set[int]] = defaultdict(set)
    offset = 0
    while True:
        resp = (
            client.table('targets')
            .select('target_id, target_name, object_id')
            .eq('field', field)
            .order('target_id')
            .range(offset, offset + page_size - 1)
            .execute()
        )
        rows = resp.data or []
        for row in rows:
            if row['object_id'] is not None:
                member_names[row['object_id']].add(row['target_name'])
                member_ids[row['object_id']].add(row['target_id'])
        if len(rows) < page_size:
            break
        offset += page_size

    return objects, dict(member_names), dict(member_ids)


# ---------------------------------------------------------------------------
# Cluster aggregation
# ---------------------------------------------------------------------------


def build_cluster_aggregates(
    cluster_indices: list[int],
    targets: list[dict],
    spectra_map: dict[str, list[dict]],
) -> ClusterAggregates:
    members = [targets[i] for i in cluster_indices]

    ra_centroid = float(np.mean([m['ra'] for m in members]))
    dec_centroid = float(np.mean([m['dec'] for m in members]))

    all_gratings: set[str] = set()
    all_snr: list[float] = []
    all_exp: list[float] = []
    n_spectra = 0
    for m in members:
        for s in spectra_map.get(m['target_name'], []):
            n_spectra += 1
            if s.get('grating'):
                all_gratings.add(s['grating'])
            if s.get('signal_to_noise') is not None:
                all_snr.append(float(s['signal_to_noise']))
            if s.get('exposure_time') is not None:
                all_exp.append(float(s['exposure_time']))

    return ClusterAggregates(
        object_name=generate_iau_name(ra_centroid, dec_centroid),
        ra=ra_centroid,
        dec=dec_centroid,
        n_targets=len(members),
        n_spectra=n_spectra,
        programs=sorted({m['program_slug'] for m in members}),
        gratings=sorted(all_gratings),
        observations=sorted({m['observation'] for m in members}),
        max_snr=max(all_snr) if all_snr else None,
        max_exposure_time=max(all_exp) if all_exp else None,
        member_target_ids=[m['target_id'] for m in members],
        member_target_names={m['target_name'] for m in members},
    )


# Centroids are means of float8 columns; the value read back from the database
# can differ from a freshly computed mean in the last bit (53.180486200000004
# vs 53.1804862), which made exact equality rewrite ~3% of a field's objects
# on every reconcile. 1e-9 deg is ~4 micro-arcsec, far below any real shift.
_POSITION_ATOL_DEG = 1e-9


def _same_position(a: float | None, b: float | None) -> bool:
    if a is None or b is None:
        return a is b
    return abs(a - b) <= _POSITION_ATOL_DEG


def _aggregates_match_object(agg: ClusterAggregates, obj: dict) -> bool:
    """True if the cluster's aggregates equal the existing object's stored aggregates.

    Used by classify() to detect no-op 1:1 matches: the cluster has identical
    membership AND identical per-spectrum aggregates to the existing object,
    so there is nothing to write. Skipping these rows avoids bumping
    objects.updated_at (which is the cursor for incremental sync) on every
    object in the field just because one observation was redeployed.

    Array columns (programs/gratings/observations) are always sorted by
    build_cluster_aggregates() before write, so list equality is valid.
    """
    return (
        agg.object_name == obj.get('object_name')
        and _same_position(agg.ra, obj.get('ra'))
        and _same_position(agg.dec, obj.get('dec'))
        and agg.n_targets == obj.get('n_targets')
        and agg.n_spectra == obj.get('n_spectra')
        and list(agg.programs) == list(obj.get('programs') or [])
        and list(agg.gratings) == list(obj.get('gratings') or [])
        and list(agg.observations) == list(obj.get('observations') or [])
        and agg.max_snr == obj.get('max_snr')
        and agg.max_exposure_time == obj.get('max_exposure_time')
    )


def deduplicate_iau_names(items: Iterable[ClusterAggregates]) -> None:
    """Resolve IAU-name collisions by appending _1, _2, ... in place."""
    seen: dict[str, int] = {}
    for agg in items:
        name = agg.object_name
        if name in seen:
            seen[name] += 1
            agg.object_name = f"{name}_{seen[name]}"
        else:
            seen[name] = 0


# ---------------------------------------------------------------------------
# Classification
# ---------------------------------------------------------------------------


def classify(
    groups: list[list[int]],
    targets: list[dict],
    existing_objects: list[dict],
    members_by_obj: dict[int, set[str]],
    spectra_map: dict[str, list[dict]],
    changed_hashes: set[tuple[str, str, str | None]],
    *,
    position_tolerance_arcsec: float = POSITION_MATCH_RADIUS_ARCSEC,
) -> Proposals:
    """Sort the (cluster × existing_object) cross-product into proposal categories.

    Algorithm:
      1. Build target → cluster map and target → existing-object map.
      2. For each existing object: which clusters did its members land in?
      3. For each cluster: which existing objects did its members come from?
      4. Classify into split / merge / update / insert / orphan.
      5. Position-match unmatched inserts against inactive objects (revival).
    """
    # Index targets by their integer key.
    target_by_id = {t['target_id']: t for t in targets}

    target_to_cluster: dict[int, int] = {}
    for ci, indices in enumerate(groups):
        for tidx in indices:
            target_to_cluster[targets[tidx]['target_id']] = ci

    obj_by_id = {o['object_id']: o for o in existing_objects}

    # Existing object FK on each target row (None for new targets). An
    # object_id that isn't among this field's existing objects is a stale or
    # cross-field membership — e.g. left behind when a prior deploy mis-placed
    # targets onto an object in another field (the (0,0) coordinate collision
    # incident, where every fixed-slit target collapsed onto one ghost object).
    # Treat it as unassigned so the cluster is classified as an insert, instead
    # of KeyError-ing on an obj_by_id lookup further down.
    target_to_obj: dict[int, int | None] = {}
    for t in targets:
        oid = t.get('object_id')   # the target's object key (integer FK)
        target_to_obj[t['target_id']] = oid if oid in obj_by_id else None

    # For each existing object: the clusters its members went to.
    obj_clusters: dict[int, set[int]] = defaultdict(set)
    for tid, obj_id in target_to_obj.items():
        if obj_id is None:
            continue
        if tid in target_to_cluster:
            obj_clusters[obj_id].add(target_to_cluster[tid])

    # For each cluster: the existing objects its members came from.
    cluster_objects: dict[int, set[int]] = defaultdict(set)
    for ci, indices in enumerate(groups):
        for tidx in indices:
            tid = targets[tidx]['target_id']
            oid = target_to_obj.get(tid)
            if oid is not None:
                cluster_objects[ci].add(oid)

    # Pre-compute aggregates for every cluster.
    aggs: list[ClusterAggregates] = [
        build_cluster_aggregates(g, targets, spectra_map) for g in groups
    ]
    deduplicate_iau_names(aggs)

    proposals = Proposals()
    handled_objects: set[int] = set()
    handled_clusters: set[int] = set()

    # 0) Complex overlaps — a cluster that is BOTH a split-daughter and a
    #    merge-sink. The two id-reuse models are incompatible, so auto-
    #    applying either one silently drops data from the other. Surface
    #    these to the operator and exclude them + their related objects
    #    from the split/merge passes below.
    overlap_cluster_indices: set[int] = set()
    for ci, oset in cluster_objects.items():
        if len(oset) <= 1:
            continue
        # Cluster is a merge-sink candidate. Is any origin object ALSO being
        # split across multiple clusters?
        split_origins = [oid for oid in oset if len(obj_clusters.get(oid, set())) > 1]
        if not split_origins:
            continue
        # Record one ComplexOverlap per split origin so the operator sees the
        # full topology. Typically there's exactly one split origin; more is
        # rare but possible.
        for split_oid in split_origins:
            sibling_clusters = sorted(obj_clusters[split_oid])
            merge_sources = [
                obj_by_id[oid] for oid in sorted(oset) if oid != split_oid
            ]
            proposals.complex_overlaps.append(ComplexOverlap(
                cluster_idx=ci,
                aggregates=aggs[ci],
                split_source=obj_by_id[split_oid],
                split_sibling_cluster_indices=sibling_clusters,
                merge_sources=merge_sources,
            ))
        overlap_cluster_indices.add(ci)
        # Mark every object involved (split origin + merge sources + all
        # sibling daughter clusters) as handled so downstream steps don't
        # second-guess the topology. The operator resolves it post-hoc.
        for oid in oset:
            handled_objects.add(oid)
            overlap_cluster_indices.update(obj_clusters.get(oid, set()))
    handled_clusters.update(overlap_cluster_indices)

    # 1) Splits — an existing object's members spread across multiple clusters.
    for obj_id, cset in obj_clusters.items():
        if len(cset) <= 1:
            continue
        if obj_id in handled_objects:
            continue  # claimed by a complex_overlaps entry above
        cluster_idx_list = sorted(cset)
        daughters = [aggs[ci] for ci in cluster_idx_list]
        # Inheritor: daughter with highest max_snr among those with ≥50%
        # overlap with the original member set; ties → first by cluster index.
        original_members = members_by_obj.get(obj_id, set())
        inheritor_idx = _choose_split_inheritor(daughters, original_members)
        proposals.splits.append(
            Split(
                object=obj_by_id[obj_id],
                daughters=daughters,
                daughter_cluster_indices=cluster_idx_list,
                inheritor_index=inheritor_idx,
            )
        )
        handled_objects.add(obj_id)
        handled_clusters.update(cluster_idx_list)

    # 2) Merges — a cluster's members came from multiple existing objects.
    for ci, oset in cluster_objects.items():
        if ci in handled_clusters or len(oset) <= 1:
            continue
        objs = [obj_by_id[oid] for oid in sorted(oset)]
        survivor, losers = _choose_merge_survivor(objs)
        proposals.merges.append(
            Merge(
                cluster_idx=ci,
                aggregates=aggs[ci],
                survivor=survivor,
                losers=losers,
            )
        )
        handled_clusters.add(ci)
        handled_objects.add(survivor['object_id'])
        handled_objects.update(o['object_id'] for o in losers)

    # 3) Updates — 1:1 match (cluster came from exactly one object, and that
    #    object's only landing cluster is this one).
    for ci, oset in cluster_objects.items():
        if ci in handled_clusters or len(oset) != 1:
            continue
        oid = next(iter(oset))
        if oid in handled_objects:
            continue
        if obj_clusters.get(oid) != {ci}:
            continue
        obj = obj_by_id[oid]
        agg = aggs[ci]
        # Skip no-op updates: same member set (enforced by the 1:1 guard
        # above) and identical aggregates. Writing these would bump
        # updated_at on every row and cause every incremental sync to re-pull
        # the full field. A reprocessed spectrum is not a reason to write: the
        # needs-review badge is membership-driven and maintained by database
        # triggers.
        # The object must already be active (inactive 1:1 matches need a
        # reactivation write in apply_proposals).
        if obj.get('is_active') and _aggregates_match_object(agg, obj):
            proposals.unchanged += 1
            handled_clusters.add(ci)
            handled_objects.add(oid)
            continue
        proposals.updates.append(
            Update(
                cluster_idx=ci,
                object=obj,
                aggregates=agg,
            )
        )
        handled_clusters.add(ci)
        handled_objects.add(oid)

    # 4) Position-match revivals — clusters with no object link, near an
    #    inactive object's centroid.
    inactive_objs = [
        o for o in existing_objects
        if not o.get('is_active') and o['object_id'] not in handled_objects
    ]
    if inactive_objs:
        revival_idx = _greedy_position_match(
            unmatched_clusters=[
                (ci, aggs[ci]) for ci in range(len(groups))
                if ci not in handled_clusters
            ],
            candidate_objects=inactive_objs,
            tolerance_arcsec=position_tolerance_arcsec,
        )
        for ci, obj in revival_idx:
            proposals.revivals.append(Revival(
                cluster_idx=ci,
                object=obj,
                aggregates=aggs[ci],
            ))
            handled_clusters.add(ci)
            handled_objects.add(obj['object_id'])

    # 5) Inserts — leftover unhandled clusters.
    for ci in range(len(groups)):
        if ci in handled_clusters:
            continue
        proposals.inserts.append(Insert(cluster_idx=ci, aggregates=aggs[ci]))

    # 6) Orphans — leftover unhandled active objects.
    for obj in existing_objects:
        if obj['object_id'] in handled_objects:
            continue
        if not obj.get('is_active'):
            continue  # already inactive, not a fresh orphan
        proposals.orphans.append(Orphan(object=obj))

    # 7) Inactive holders of names that live objects are about to take.
    proposals.renames = _plan_inactive_renames(
        proposals, existing_objects, handled_objects,
    )

    return proposals


def _choose_split_inheritor(
    daughters: list[ClusterAggregates],
    original_members: set[str],
) -> int:
    """Pick the daughter with max_snr that overlaps original members ≥50%."""
    eligible: list[tuple[int, float]] = []
    for i, d in enumerate(daughters):
        overlap = len(d.member_target_names & original_members)
        if not original_members:
            ratio = 0.0
        else:
            ratio = overlap / len(original_members)
        if ratio >= 0.5:
            eligible.append((i, d.max_snr or 0.0))
    if not eligible:
        # Fall back to overall max_snr — keeps behavior defined when the
        # original membership has been completely reshuffled.
        eligible = [(i, d.max_snr or 0.0) for i, d in enumerate(daughters)]
    eligible.sort(key=lambda t: (-t[1], t[0]))
    return eligible[0][0]


def _choose_merge_survivor(objs: list[dict]) -> tuple[dict, list[dict]]:
    """Highest redshift_quality wins; tie → most recent last_inspected_at, then max_snr."""
    def key(o: dict) -> tuple:
        return (
            -(o.get('redshift_quality') or 0),
            -_iso_to_epoch(o.get('last_inspected_at')),
            -(o.get('max_snr') or 0.0),
            o['object_id'],
        )
    ranked = sorted(objs, key=key)
    return ranked[0], ranked[1:]


def _iso_to_epoch(iso: str | None) -> float:
    if iso is None:
        return 0.0
    try:
        return datetime.fromisoformat(iso.replace('Z', '+00:00')).timestamp()
    except (ValueError, AttributeError):
        return 0.0


def _greedy_position_match(
    unmatched_clusters: list[tuple[int, ClusterAggregates]],
    candidate_objects: list[dict],
    tolerance_arcsec: float,
) -> list[tuple[int, dict]]:
    """Greedy distance-sorted 1:1 match between clusters and candidate objects."""
    if not unmatched_clusters or not candidate_objects:
        return []
    cluster_coords = SkyCoord(
        ra=[a.ra for _, a in unmatched_clusters] * u.deg,
        dec=[a.dec for _, a in unmatched_clusters] * u.deg,
    )
    obj_coords = SkyCoord(
        ra=[o['ra'] for o in candidate_objects] * u.deg,
        dec=[o['dec'] for o in candidate_objects] * u.deg,
    )
    pairs: list[tuple[float, int, int]] = []
    for i, c_coord in enumerate(cluster_coords):
        seps = c_coord.separation(obj_coords).arcsec
        for j, sep in enumerate(seps):
            if sep <= tolerance_arcsec:
                pairs.append((float(sep), i, j))
    pairs.sort()
    used_clusters: set[int] = set()
    used_objects: set[int] = set()
    matches: list[tuple[int, dict]] = []
    for _, i, j in pairs:
        if i in used_clusters or j in used_objects:
            continue
        used_clusters.add(i)
        used_objects.add(j)
        matches.append((unmatched_clusters[i][0], candidate_objects[j]))
    return matches


# ---------------------------------------------------------------------------
# CLI confirmation for splits/merges
# ---------------------------------------------------------------------------


def confirm_proposals(
    proposals: Proposals,
    *,
    yes: bool,
    dry_run: bool,
    abort_on_changes: bool = False,
) -> None:
    """Print split/merge proposals; require confirm unless --yes/--dry-run.

    `abort_on_changes` is set by the in-deploy caller: rather than prompting
    in the middle of a deploy run, we abort hard and tell the operator to
    resolve interactively via `campfire deploy objects reconcile`.

    ``complex_overlaps`` are ALWAYS fatal: the split+merge ambiguity cannot
    be auto-resolved without silently dropping inspection state from one
    side. They force the operator into `campfire deploy objects split` /
    `merge` resolution (or `rebuild --force` as an escape hatch).
    """
    if proposals.complex_overlaps:
        print()
        print(f"  ERROR: {len(proposals.complex_overlaps)} split+merge overlap(s):")
        for ov in proposals.complex_overlaps:
            print(f"    OVERLAP → cluster {ov.aggregates.object_name} "
                  f"({ov.aggregates.n_targets} targets)")
            print(f"      • split source: {ov.split_source['object_name']} "
                  f"(id={ov.split_source['object_id']}) — also spreads to "
                  f"{len(ov.split_sibling_cluster_indices) - 1} other cluster(s)")
            for src in ov.merge_sources:
                print(f"      • merge source: {src['object_name']} (id={src['object_id']}, "
                      f"q={src.get('redshift_quality')}, max_snr={src.get('max_snr')})")
        raise click.ClickException(
            "Split+merge overlap detected. These topologies cannot be safely "
            "auto-resolved — inspection state on one side would be silently "
            "dropped. Resolve manually with:\n"
            "    campfire deploy objects split --object <id>\n"
            "    campfire deploy objects merge --into <id> --from <id>\n"
            "Or, if the old topology is unrecoverable, use:\n"
            "    campfire deploy objects rebuild --field <name> --force"
        )

    if not proposals.splits and not proposals.merges:
        return
    print()
    print(f"  Detected {len(proposals.splits)} split(s), {len(proposals.merges)} merge(s):")
    for s in proposals.splits:
        print(f"    SPLIT {s.object['object_name']} (id={s.object['object_id']}) → {len(s.daughters)} daughters")
        for i, d in enumerate(s.daughters):
            tag = " ← inherits state" if i == s.inheritor_index else ""
            print(f"      • {d.object_name}: {d.n_targets} targets, max_snr={d.max_snr}{tag}")
    for m in proposals.merges:
        print(f"    MERGE → {m.aggregates.object_name} ({m.aggregates.n_targets} targets)")
        print(f"      • survivor:  {m.survivor['object_name']} (id={m.survivor['object_id']}, "
              f"q={m.survivor.get('redshift_quality')}, max_snr={m.survivor.get('max_snr')})")
        for loser in m.losers:
            print(f"      • soft-deleted: {loser['object_name']} (id={loser['object_id']}, "
                  f"q={loser.get('redshift_quality')}, max_snr={loser.get('max_snr')})")
    if dry_run or yes:
        return
    if abort_on_changes:
        raise click.ClickException(
            "Splits/merges detected during deploy. Resolve them interactively with:\n"
            "    campfire deploy objects reconcile --field <name>\n"
            "Then re-run the deploy."
        )
    if not sys.stdin.isatty():
        raise click.ClickException(
            "Splits/merges require interactive confirmation. "
            "Pass --yes to skip the prompt in non-interactive mode."
        )
    click.confirm("Apply these split/merge changes?", abort=True)


def _plan_inactive_renames(
    proposals: Proposals,
    existing_objects: list[dict],
    handled_objects: set[int],
) -> list[Rename]:
    """Move inactive objects off IAU names that live objects are about to take.

    A centroid shift can rename an existing object (update, revival, merge
    survivor, split daughter) to an IAU name still held by an object that is
    inactive at the end of this reconcile: an older soft-deleted ghost, or an
    orphan being soft-deleted now. ``objects.object_name`` is globally unique, so
    the write would fail. The inactive holder is renamed ``<name>_N`` instead;
    every FK to objects is by the integer object_id, so nothing else changes.

    Inserts are deliberately excluded: the apply RPC upserts on object_name and
    re-adopts a holder row (ghost recovery). Collisions with an object that
    stays active can't occur here, because every active object with members is
    in a cluster and cluster names are already de-duplicated (two live objects
    on the same name are a clustering/merge matter, not a rename).
    """
    holders: dict[str, dict] = {}
    for obj in existing_objects:
        if obj['object_id'] not in handled_objects and not obj.get('is_active'):
            holders[obj['object_name']] = obj
    for o in proposals.orphans:
        holders[o.object['object_name']] = o.object
    if not holders:
        return []

    claimed: list[str] = [u.aggregates.object_name for u in proposals.updates]
    claimed += [r.aggregates.object_name for r in proposals.revivals]
    claimed += [m.aggregates.object_name for m in proposals.merges]
    claimed += [d.object_name for s in proposals.splits for d in s.daughters]

    taken = {o['object_name'] for o in existing_objects}
    taken.update(claimed)
    taken.update(i.aggregates.object_name for i in proposals.inserts)

    renames: list[Rename] = []
    for name in claimed:
        obj = holders.pop(name, None)
        if obj is None:
            continue
        n = 1
        while f"{name}_{n}" in taken:
            n += 1
        new = f"{name}_{n}"
        taken.add(new)
        renames.append(Rename(object=obj, new_object_name=new))
    return renames


def _apply_renames(client: Client, renames: list[Rename], now: str) -> None:
    """Rename inactive holders before anything takes their names.

    Runs ahead of the apply RPC rather than inside it. A renamed holder is
    inactive and memberless, so the rename is harmless even if the apply that
    follows fails, and a rerun simply finds no collision.
    """
    for r in renames:
        client.table('objects').update({
            'object_name': r.new_object_name,
            'updated_at': now,
        }).eq('object_id', r.object['object_id']).execute()


# ---------------------------------------------------------------------------
# Apply
# ---------------------------------------------------------------------------


def apply_proposals(
    client: Client, field: str, proposals: Proposals,
) -> tuple[dict[str, int], set[int]]:
    """Execute the reconciliation against Supabase.

    Returns:
        (stats, changed_object_ids). The set contains the union of
        object keys (objects.object_id) that were inserted, revived, updated, split (parent
        plus daughters), or merged (survivor). Soft-deleted orphans and
        merge losers are excluded — downstream consumers (e.g. photometry)
        don't need to re-process them.

    Dispatch: the deploy path (inserts / revivals / updates / orphans — no
    splits or merges, which are blocked pre-apply by abort_on_split_merge)
    goes through the atomic ``apply_object_reconciliation`` RPC so the entire
    apply is one transaction and can never strand ghost objects (GitHub #184).
    The operator-only split/merge path keeps the legacy per-call apply, which
    also migrates photometry and list membership in Python.
    """
    if proposals.complex_overlaps:
        raise RuntimeError(
            f"apply_proposals called with {len(proposals.complex_overlaps)} "
            "unresolved complex_overlaps. confirm_proposals should have "
            "aborted before reaching this point."
        )
    now = datetime.now(timezone.utc).isoformat()
    _apply_renames(client, proposals.renames, now)
    if proposals.splits or proposals.merges:
        return _apply_proposals_legacy(client, field, proposals, now)
    if not (
        proposals.inserts or proposals.revivals
        or proposals.updates or proposals.orphans
    ):
        return {}, set()
    return _apply_proposals_rpc(client, field, proposals, now)


def _agg_payload(agg: ClusterAggregates) -> dict:
    """Serialize a ClusterAggregates to a JSON-safe dict for the apply RPC.

    The member targets' keys ride inside the element (``member_target_db_ids``,
    the RPC's input key) so the RPC can set FKs in the same transaction as the
    insert. member_target_names (a set) is dropped: not JSON-serializable and
    not needed server-side.
    """
    return {
        'object_name': agg.object_name,
        'ra': agg.ra,
        'dec': agg.dec,
        'n_targets': agg.n_targets,
        'n_spectra': agg.n_spectra,
        'programs': agg.programs,
        'gratings': agg.gratings,
        'observations': agg.observations,
        'max_snr': agg.max_snr,
        'max_exposure_time': agg.max_exposure_time,
        'member_target_db_ids': list(agg.member_target_ids),
    }


def _apply_proposals_rpc(
    client: Client, field: str, proposals: Proposals, now: str,
) -> tuple[dict[str, int], set[int]]:
    """Atomic deploy-path apply via the apply_object_reconciliation RPC.

    Builds the JSON-safe payload, makes a single RPC call (one transaction:
    inserts + revivals + updates + orphan soft-deletes + all target FK
    assignment), and parses the returned id maps back into the
    (stats, changed_ids) contract.
    """
    inserts = [_agg_payload(p.aggregates) for p in proposals.inserts]
    revivals = [
        {**_agg_payload(r.aggregates), 'object_id': r.object['object_id']}
        for r in proposals.revivals
    ]
    updates = [
        {
            **_agg_payload(u.aggregates),
            'object_id': u.object['object_id'],
            'reactivate': not u.object.get('is_active'),
        }
        for u in proposals.updates
    ]
    orphan_ids = [o.object['object_id'] for o in proposals.orphans]

    resp = client.rpc('apply_object_reconciliation', {
        'p_field': field,
        'p_inserts': inserts,
        'p_revivals': revivals,
        'p_updates': updates,
        'p_orphan_ids': orphan_ids,
        'p_updated_at': now,
    }).execute()

    data = resp.data
    if isinstance(data, list):  # defensive: some clients wrap scalar returns
        data = data[0] if data else {}
    data = data or {}

    insert_id_map = data.get('insert_id_map') or {}
    inserted_ids = [int(v) for v in insert_id_map.values()]
    revived_ids = [int(x) for x in (data.get('revived_ids') or [])]
    updated_ids = [int(x) for x in (data.get('updated_ids') or [])]

    stats: dict[str, int] = defaultdict(int)
    stats['inserted'] = len(inserted_ids)
    stats['revived'] = len(revived_ids)
    stats['updated'] = len(updated_ids)
    stats['reactivated'] = int(data.get('reactivated_count') or 0)
    stats['soft_deleted'] = int(data.get('orphaned_count') or 0)
    stats['target_fks_set'] = int(data.get('target_fks_set') or 0)

    changed_ids = set(inserted_ids) | set(revived_ids) | set(updated_ids)
    return dict(stats), changed_ids


def _apply_proposals_legacy(
    client: Client, field: str, proposals: Proposals, now: str,
) -> tuple[dict[str, int], set[int]]:
    """Per-call apply for the operator split/merge path.

    NOT atomic — retained for the interactive path because splits/merges also
    migrate photometry and object_list_members in Python. Splits/merges never
    reach this on the deploy path (abort_on_split_merge), where the atomic
    _apply_proposals_rpc is used instead.
    """
    stats = defaultdict(int)

    # The order matters: inserts must run before target FK updates that
    # reference them, and merge survivors must absorb associated state from
    # losers before the losers are soft-deleted.

    # Track (cluster_idx → object_id) for FK assignment at the end.
    cluster_to_object_id: dict[int, int] = {}
    # Track touched object keys (returned for downstream consumers).
    changed_ids: set[int] = set()

    # 1. Inserts — brand-new objects.
    if proposals.inserts:
        new_records = [
            _aggregate_to_insert_dict(p.aggregates, field, now)
            for p in proposals.inserts
        ]
        ids = _insert_objects(client, new_records)
        for p, oid in zip(proposals.inserts, ids):
            cluster_to_object_id[p.cluster_idx] = oid
            changed_ids.add(oid)
        stats['inserted'] += len(ids)

    # 2. Revivals — reactivate inactive objects, re-set centroid + aggregates.
    for r in proposals.revivals:
        client.table('objects').update({
            'is_active': True,
            'object_name': r.aggregates.object_name,
            'ra': r.aggregates.ra,
            'dec': r.aggregates.dec,
            'n_targets': r.aggregates.n_targets,
            'n_spectra': r.aggregates.n_spectra,
            'programs': r.aggregates.programs,
            'gratings': r.aggregates.gratings,
            'observations': r.aggregates.observations,
            'max_snr': r.aggregates.max_snr,
            'max_exposure_time': r.aggregates.max_exposure_time,
            'updated_at': now,
        }).eq('object_id', r.object['object_id']).execute()
        cluster_to_object_id[r.cluster_idx] = r.object['object_id']
        changed_ids.add(r.object['object_id'])
        stats['revived'] += 1

    # 3. Updates — refresh aggregates on matched objects.
    for u in proposals.updates:
        patch = _aggregate_to_update_dict(u.aggregates, now)
        # Membership-based match won an inactive object back — reactivate so
        # the UI stops treating it as soft-deleted.
        if not u.object.get('is_active'):
            patch['is_active'] = True
            stats['reactivated'] += 1
        client.table('objects').update(patch).eq('object_id', u.object['object_id']).execute()
        cluster_to_object_id[u.cluster_idx] = u.object['object_id']
        changed_ids.add(u.object['object_id'])
        stats['updated'] += 1

    # 4. Splits — id-reuse for the inheritor; insert new objects for the rest.
    for s in proposals.splits:
        original_centroid = (s.object['ra'], s.object['dec'])
        new_object_ids: list[int] = []
        for i, d in enumerate(s.daughters):
            ci = s.daughter_cluster_indices[i]
            if i == s.inheritor_index:
                # Reuse the existing object key; refresh aggregates + centroid.
                patch = _aggregate_to_update_dict(d, now)
                client.table('objects').update(patch).eq('object_id', s.object['object_id']).execute()
                cluster_to_object_id[ci] = s.object['object_id']
                new_object_ids.append(s.object['object_id'])
            else:
                rec = _aggregate_to_insert_dict(d, field, now)
                resp = client.table('objects').insert(rec).execute()
                new_id = resp.data[0]['object_id']
                cluster_to_object_id[ci] = new_id
                new_object_ids.append(new_id)
        # Photometry rows attached to the original object: move to whichever
        # daughter is closest in centroid.
        _migrate_split_photometry(
            client, s.object['object_id'], original_centroid,
            [(nid, (d.ra, d.dec)) for nid, d in zip(new_object_ids, s.daughters)],
        )
        changed_ids.update(new_object_ids)
        stats['split'] += 1
        stats['inserted'] += len(s.daughters) - 1

    # 5. Merges — id-reuse for the survivor; absorb losers' associated state.
    for m in proposals.merges:
        # Update survivor's centroid + aggregates.
        patch = _aggregate_to_update_dict(m.aggregates, now)
        client.table('objects').update(patch).eq('object_id', m.survivor['object_id']).execute()
        cluster_to_object_id[m.cluster_idx] = m.survivor['object_id']
        changed_ids.add(m.survivor['object_id'])
        # Absorb state from losers, then soft-delete them.
        for loser in m.losers:
            _absorb_loser_state(client, loser_id=loser['object_id'],
                                survivor_id=m.survivor['object_id'])
            client.table('objects').update({
                'is_active': False,
                'updated_at': now,
            }).eq('object_id', loser['object_id']).execute()
        stats['merged'] += 1
        stats['soft_deleted'] += len(m.losers)

    # 6. Orphans — soft-delete (associated state stays attached).
    for o in proposals.orphans:
        client.table('objects').update({
            'is_active': False,
            'updated_at': now,
        }).eq('object_id', o.object['object_id']).execute()
        stats['soft_deleted'] += 1

    # 7. Set target FKs in bulk.
    pairs: list[dict] = []
    for proposal_list in (proposals.updates, proposals.inserts, proposals.revivals):
        for p in proposal_list:
            agg = p.aggregates
            ci = p.cluster_idx
            for tid in agg.member_target_ids:
                pairs.append({'target_id': tid, 'object_id': cluster_to_object_id[ci]})
    for s in proposals.splits:
        for i, ci in enumerate(s.daughter_cluster_indices):
            agg = s.daughters[i]
            for tid in agg.member_target_ids:
                pairs.append({'target_id': tid, 'object_id': cluster_to_object_id[ci]})
    for m in proposals.merges:
        for tid in m.aggregates.member_target_ids:
            pairs.append({'target_id': tid, 'object_id': cluster_to_object_id[m.cluster_idx]})
    if pairs:
        for i in range(0, len(pairs), BATCH_SIZE):
            chunk = pairs[i:i + BATCH_SIZE]
            client.rpc('bulk_set_target_object_fks', {
                'p_pairs': chunk,
                'p_updated_at': now,
            }).execute()
        stats['target_fks_set'] += len(pairs)

    return dict(stats), changed_ids


# ---------------------------------------------------------------------------
# Apply helpers (db side)
# ---------------------------------------------------------------------------


def _aggregate_to_insert_dict(agg: ClusterAggregates, field: str, now: str) -> dict:
    return {
        'object_name': agg.object_name,
        'field': field,
        'ra': agg.ra,
        'dec': agg.dec,
        'n_targets': agg.n_targets,
        'n_spectra': agg.n_spectra,
        'programs': agg.programs,
        'gratings': agg.gratings,
        'observations': agg.observations,
        'max_snr': agg.max_snr,
        'max_exposure_time': agg.max_exposure_time,
        'updated_at': now,
        # New objects start with no inspection state. is_active and version
        # get their column defaults (true, 1).
    }


def _aggregate_to_update_dict(agg: ClusterAggregates, now: str) -> dict:
    return {
        'object_name': agg.object_name,
        'ra': agg.ra,
        'dec': agg.dec,
        'n_targets': agg.n_targets,
        'n_spectra': agg.n_spectra,
        'programs': agg.programs,
        'gratings': agg.gratings,
        'observations': agg.observations,
        'max_snr': agg.max_snr,
        'max_exposure_time': agg.max_exposure_time,
        'updated_at': now,
    }


def _insert_objects(client: Client, records: list[dict]) -> list[int]:
    """Batch-insert objects, return their keys (object_id) in input order."""
    ids: list[int] = []
    for i in range(0, len(records), BATCH_SIZE):
        batch = records[i:i + BATCH_SIZE]
        # `.insert(...).execute()` returns rows in input order under
        # PostgREST; use the object_name roundtrip to be safe.
        resp = client.table('objects').insert(batch).execute()
        # Map by object_name to handle any reordering.
        by_name = {row['object_name']: row['object_id'] for row in resp.data}
        ids.extend(by_name[r['object_name']] for r in batch)
    return ids


def _absorb_loser_state(client: Client, *, loser_id: int, survivor_id: int) -> None:
    """Migrate comments, list memberships, and photometry from loser → survivor.

    - Comments: re-point comments.object_id → survivor (concatenation).
    - List membership: union into survivor (deduped by list_id).
    - Photometry: re-point catalog_matches.object_id → survivor (no dedup).
    """
    # Comments
    client.table('comments').update(
        {'object_id': survivor_id}
    ).eq('object_id', loser_id).execute()

    # List members — fetch survivor's existing list_ids first to dedup.
    survivor_lists_resp = (
        client.table('object_list_members')
        .select('list_id')
        .eq('object_id', survivor_id)
        .execute()
    )
    survivor_list_ids = {r['list_id'] for r in survivor_lists_resp.data or []}
    loser_lists_resp = (
        client.table('object_list_members')
        .select('id, list_id')
        .eq('object_id', loser_id)
        .execute()
    )
    to_move: list[int] = []
    to_delete: list[int] = []
    for r in loser_lists_resp.data or []:
        if r['list_id'] in survivor_list_ids:
            to_delete.append(r['id'])
        else:
            to_move.append(r['id'])
    if to_move:
        for i in range(0, len(to_move), BATCH_SIZE):
            chunk = to_move[i:i + BATCH_SIZE]
            client.table('object_list_members').update(
                {'object_id': survivor_id}
            ).in_('id', chunk).execute()
    if to_delete:
        for i in range(0, len(to_delete), BATCH_SIZE):
            chunk = to_delete[i:i + BATCH_SIZE]
            client.table('object_list_members').delete().in_('id', chunk).execute()

    # Photometry — re-point all rows; downstream UI may surface multiple.
    client.table('catalog_matches').update(
        {'object_id': survivor_id}
    ).eq('object_id', loser_id).execute()


def _migrate_split_photometry(
    client: Client,
    original_object_id: int,
    original_centroid: tuple[float, float],
    daughters: list[tuple[int, tuple[float, float]]],
) -> None:
    """For each photometry row attached to the pre-split object, move it to
    whichever daughter centroid it's closest to."""
    resp = (
        client.table('catalog_matches')
        .select('match_id, ra, dec')
        .eq('object_id', original_object_id)
        .execute()
    )
    rows = resp.data or []
    if not rows:
        return
    daughter_ids = np.array([d[0] for d in daughters])
    daughter_ras = np.array([d[1][0] for d in daughters])
    daughter_decs = np.array([d[1][1] for d in daughters])
    for row in rows:
        ra = row['ra'] if row['ra'] is not None else original_centroid[0]
        dec = row['dec'] if row['dec'] is not None else original_centroid[1]
        cos_dec = np.cos(np.radians(dec))
        d2 = ((daughter_ras - ra) * cos_dec) ** 2 + (daughter_decs - dec) ** 2
        target = int(daughter_ids[int(np.argmin(d2))])
        if target != original_object_id:
            client.table('catalog_matches').update(
                {'object_id': target}
            ).eq('match_id', row['match_id']).execute()


# ---------------------------------------------------------------------------
# Compute objects.redshift_auto from member spectra
# ---------------------------------------------------------------------------


def compute_object_redshift_auto(client: Client, field: str) -> int:
    """Set objects.redshift_auto from best member spectrum under grating priority.

    Wraps the SQL function of the same name. Explicit priority: PRISM >
    G395M > G395H > G235M > G235H > G140M > G140H; tiebreak on longest
    exposure_time. When a grating auto-fit agrees with the PRISM anchor
    within |dz|/(1+z) < 0.01, the best such grating redshift is adopted for
    its higher precision. Objects whose members have no spectra with
    redshift_auto are nulled out.
    """
    resp = client.rpc('compute_object_redshift_auto', {'p_field': field}).execute()
    return int(resp.data) if resp.data is not None else 0


# ---------------------------------------------------------------------------
# Operator-driven split / merge (post-hoc resolution of ambiguous topologies)
# ---------------------------------------------------------------------------


def resolve_object_ref(client: Client, ref: str) -> dict:
    """Look up an object by either its integer key (``object_id``) or its IAU
    ``object_name``.

    Returns the full row. Raises ``click.ClickException`` on miss / ambiguity.
    """
    fields = (
        'object_id, object_name, field, ra, dec, is_active, '
        'redshift_quality, last_inspected_at, max_snr, '
        'redshift_inspected, redshift_auto, last_inspected_by, '
        'last_data_change_at, version'
    )
    q = client.table('objects').select(fields)
    try:
        object_id = int(ref)
        resp = q.eq('object_id', object_id).execute()
    except ValueError:
        resp = q.eq('object_name', ref).execute()
    rows = resp.data or []
    if not rows:
        raise click.ClickException(f"No object found for ref '{ref}'.")
    if len(rows) > 1:
        raise click.ClickException(
            f"Object ref '{ref}' is ambiguous ({len(rows)} matches). "
            "Use the integer DB id instead."
        )
    return rows[0]


def _fetch_targets_for_object(client: Client, object_id: int) -> list[dict]:
    """Return all currently-linked targets for an object (by its integer key)."""
    fields = 'target_id, target_name, ra, dec, program_slug, observation, field'
    rows: list[dict] = []
    offset = 0
    page_size = 500
    while True:
        resp = (
            client.table('targets').select(fields)
            .eq('object_id', object_id)
            .order('target_id')
            .range(offset, offset + page_size - 1)
            .execute()
        )
        chunk = resp.data or []
        rows.extend(chunk)
        if len(chunk) < page_size:
            break
        offset += page_size
    return rows


def _aggregates_from_targets(
    targets_subset: list[dict], spectra_map: dict[str, list[dict]],
) -> ClusterAggregates:
    """Recompute ClusterAggregates for an explicit subset of targets.

    Shared shape with ``build_cluster_aggregates`` but driven by concrete
    target rows (not FoF groups).
    """
    if not targets_subset:
        raise ValueError("Cannot aggregate an empty target set.")
    ra_centroid = float(np.mean([t['ra'] for t in targets_subset]))
    dec_centroid = float(np.mean([t['dec'] for t in targets_subset]))
    all_gratings: set[str] = set()
    all_snr: list[float] = []
    all_exp: list[float] = []
    n_spectra = 0
    for t in targets_subset:
        for s in spectra_map.get(t['target_name'], []):
            n_spectra += 1
            if s.get('grating'):
                all_gratings.add(s['grating'])
            if s.get('signal_to_noise') is not None:
                all_snr.append(float(s['signal_to_noise']))
            if s.get('exposure_time') is not None:
                all_exp.append(float(s['exposure_time']))
    return ClusterAggregates(
        object_name=generate_iau_name(ra_centroid, dec_centroid),
        ra=ra_centroid,
        dec=dec_centroid,
        n_targets=len(targets_subset),
        n_spectra=n_spectra,
        programs=sorted({t['program_slug'] for t in targets_subset}),
        gratings=sorted(all_gratings),
        observations=sorted({t['observation'] for t in targets_subset}),
        max_snr=max(all_snr) if all_snr else None,
        max_exposure_time=max(all_exp) if all_exp else None,
        member_target_ids=[t['target_id'] for t in targets_subset],
        member_target_names={t['target_name'] for t in targets_subset},
    )


def _disambiguate_iau_against_field(
    client: Client, field: str, candidate: str,
) -> str:
    """Suffix ``_1``, ``_2``, ... onto the candidate IAU name until it's
    unique within the field."""
    resp = (
        client.table('objects').select('object_name')
        .eq('field', field)
        .ilike('object_name', f"{candidate}%")
        .execute()
    )
    taken = {r['object_name'] for r in resp.data or []}
    if candidate not in taken:
        return candidate
    i = 1
    while f"{candidate}_{i}" in taken:
        i += 1
    return f"{candidate}_{i}"


def split_object(
    client: Client,
    object_ref: str,
    move_target_names: list[str],
    *,
    dry_run: bool = False,
    yes: bool = False,
) -> dict[str, int]:
    """Split ``object_ref`` into two objects: the moved target set (by target
    name) and the remainder. The remainder keeps the original object key (and thus all
    inspection state, comments, list memberships, and photometry).

    The new object starts with a fresh row, a coordinate-derived IAU name,
    and no inspection state. Photometry attached to the original object is
    re-linked by spatial proximity to the closer of the two new centroids.
    """
    obj = resolve_object_ref(client, object_ref)
    if not obj.get('is_active'):
        raise click.ClickException(
            f"Object {obj['object_name']} (id={obj['object_id']}) is inactive. "
            "Reactivate it via reconcile before splitting."
        )

    targets = _fetch_targets_for_object(client, obj['object_id'])
    target_by_name = {t['target_name']: t for t in targets}

    missing = [name for name in move_target_names if name not in target_by_name]
    if missing:
        raise click.ClickException(
            f"Target(s) not linked to {obj['object_name']}: {', '.join(missing)}"
        )
    if len(move_target_names) == 0:
        raise click.ClickException("Nothing to move (--move is empty).")
    if len(move_target_names) >= len(targets):
        raise click.ClickException(
            "Cannot split off every target — the remainder would be empty."
        )

    move_set = set(move_target_names)
    moved_targets = [t for t in targets if t['target_name'] in move_set]
    keep_targets = [t for t in targets if t['target_name'] not in move_set]

    target_names = [t['target_name'] for t in targets]
    spectra_map = fetch_spectra_metadata(client, target_names)

    moved_agg = _aggregates_from_targets(moved_targets, spectra_map)
    keep_agg = _aggregates_from_targets(keep_targets, spectra_map)
    moved_agg.object_name = _disambiguate_iau_against_field(
        client, obj['field'], moved_agg.object_name,
    )

    print(f"  Splitting {obj['object_name']} (id={obj['object_id']}):")
    print(f"    Keep ({len(keep_targets)} targets) → remains id={obj['object_id']}, "
          f"new name {keep_agg.object_name}")
    print(f"    Move ({len(moved_targets)} targets) → new object "
          f"{moved_agg.object_name}")

    if dry_run:
        print("  Dry run — no changes.")
        return {'kept': len(keep_targets), 'moved': len(moved_targets)}
    if not yes and sys.stdin.isatty():
        click.confirm("Apply split?", abort=True)

    now = datetime.now(timezone.utc).isoformat()

    # 1) Insert the new object for moved targets.
    new_rec = _aggregate_to_insert_dict(moved_agg, obj['field'], now)
    resp = client.table('objects').insert(new_rec).execute()
    new_id = resp.data[0]['object_id']

    # 2) Update original with its new aggregates (kept subset).
    patch = _aggregate_to_update_dict(keep_agg, now)
    client.table('objects').update(patch).eq('object_id', obj['object_id']).execute()

    # 3) Re-point moved target FKs to the new object.
    pairs = [{'target_id': t['target_id'], 'object_id': new_id} for t in moved_targets]
    for i in range(0, len(pairs), BATCH_SIZE):
        chunk = pairs[i:i + BATCH_SIZE]
        client.rpc('bulk_set_target_object_fks', {
            'p_pairs': chunk, 'p_updated_at': now,
        }).execute()

    # 4) Re-link photometry by proximity to the closer centroid.
    _migrate_split_photometry(
        client, obj['object_id'], (obj['ra'], obj['dec']),
        [(obj['object_id'], (keep_agg.ra, keep_agg.dec)),
         (new_id, (moved_agg.ra, moved_agg.dec))],
    )

    # 5) Recompute objects.redshift_auto for the field.
    compute_object_redshift_auto(client, obj['field'])

    print(f"  Done. new_id={new_id}")
    return {'kept': len(keep_targets), 'moved': len(moved_targets),
            'new_object_id': new_id}


def merge_objects(
    client: Client,
    survivor_ref: str,
    source_refs: list[str],
    *,
    dry_run: bool = False,
    yes: bool = False,
) -> dict[str, int]:
    """Merge each ``source_refs`` object into ``survivor_ref``.

    The survivor keeps its object key (and inspection state). Each source's
    comments, list memberships, and photometry are absorbed via
    ``_absorb_loser_state`` and its targets re-pointed; the source is
    then soft-deleted.
    """
    survivor = resolve_object_ref(client, survivor_ref)
    if not survivor.get('is_active'):
        raise click.ClickException(
            f"Survivor {survivor['object_name']} (id={survivor['object_id']}) is "
            "inactive. Reactivate it via reconcile before merging into it."
        )
    if not source_refs:
        raise click.ClickException("No --from sources given.")

    sources = [resolve_object_ref(client, r) for r in source_refs]
    for s in sources:
        if s['object_id'] == survivor['object_id']:
            raise click.ClickException(
                f"--from {s['object_name']} is the same as --into; "
                "cannot merge an object into itself."
            )
        if s['field'] != survivor['field']:
            raise click.ClickException(
                f"Cross-field merge rejected: {s['object_name']} is in "
                f"{s['field']} but survivor is in {survivor['field']}."
            )

    # Recompute combined aggregates.
    all_object_ids = [survivor['object_id']] + [s['object_id'] for s in sources]
    targets: list[dict] = []
    for oid in all_object_ids:
        targets.extend(_fetch_targets_for_object(client, oid))
    target_names = [t['target_name'] for t in targets]
    spectra_map = fetch_spectra_metadata(client, target_names)
    combined_agg = _aggregates_from_targets(targets, spectra_map)
    # Keep the survivor's existing object_name to avoid renaming URLs.
    combined_agg.object_name = survivor['object_name']

    print(f"  Merging into survivor {survivor['object_name']} (id={survivor['object_id']}):")
    for s in sources:
        print(f"    + {s['object_name']} (id={s['object_id']}, q={s.get('redshift_quality')})")
    print(f"    Combined: {combined_agg.n_targets} targets, "
          f"{combined_agg.n_spectra} spectra, centroid "
          f"({combined_agg.ra:.6f}, {combined_agg.dec:.6f})")

    if dry_run:
        print("  Dry run — no changes.")
        return {'survivor_id': survivor['object_id'], 'absorbed': len(sources)}
    if not yes and sys.stdin.isatty():
        click.confirm("Apply merge?", abort=True)

    now = datetime.now(timezone.utc).isoformat()

    # 1) Update survivor with combined aggregates.
    patch = _aggregate_to_update_dict(combined_agg, now)
    client.table('objects').update(patch).eq('object_id', survivor['object_id']).execute()

    # 2) For each source: absorb state, re-point targets, soft-delete.
    for src in sources:
        _absorb_loser_state(client, loser_id=src['object_id'], survivor_id=survivor['object_id'])
        src_targets = _fetch_targets_for_object(client, src['object_id'])
        if src_targets:
            pairs = [{'target_id': t['target_id'], 'object_id': survivor['object_id']}
                     for t in src_targets]
            for i in range(0, len(pairs), BATCH_SIZE):
                chunk = pairs[i:i + BATCH_SIZE]
                client.rpc('bulk_set_target_object_fks', {
                    'p_pairs': chunk, 'p_updated_at': now,
                }).execute()
        client.table('objects').update({
            'is_active': False,
            'updated_at': now,
        }).eq('object_id', src['object_id']).execute()

    # 3) Recompute objects.redshift_auto for the field.
    compute_object_redshift_auto(client, survivor['field'])

    print(f"  Done. survivor_id={survivor['object_id']}")
    return {'survivor_id': survivor['object_id'], 'absorbed': len(sources)}


# ---------------------------------------------------------------------------
# Reporting
# ---------------------------------------------------------------------------


def print_summary(field: str, proposals: Proposals, stats: dict[str, int] | None) -> None:
    n_clusters = (
        proposals.unchanged
        + len(proposals.updates) + len(proposals.inserts) + len(proposals.revivals)
        + sum(len(s.daughters) for s in proposals.splits)
        + len(proposals.merges)
    )
    print()
    print(f"  Reconciliation summary ({field}):")
    print(f"    Clusters:        {n_clusters}")
    print(f"    Unchanged:       {proposals.unchanged}")
    print(f"    Updates:         {len(proposals.updates)}")
    print(f"    Inserts:         {len(proposals.inserts)}")
    print(f"    Revivals:        {len(proposals.revivals)}")
    print(f"    Splits:          {len(proposals.splits)}")
    print(f"    Merges:          {len(proposals.merges)}")
    print(f"    Orphans:         {len(proposals.orphans)}")
    if proposals.renames:
        print(f"    Renamed:         {len(proposals.renames)} inactive (name taken by a live object)")
        for r in proposals.renames[:10]:
            print(f"      {r.object['object_id']}: {r.object['object_name']} -> {r.new_object_name}")
    if proposals.complex_overlaps:
        print(f"    Overlaps:        {len(proposals.complex_overlaps)} (split+merge — operator must resolve)")
    if stats:
        if stats.get('reactivated'):
            print(f"    reactivated: {stats['reactivated']}")


# ---------------------------------------------------------------------------
# Top-level orchestrator
# ---------------------------------------------------------------------------


def reconcile_field_objects(
    client: Client,
    field: str,
    *,
    radius: float = DEFAULT_FOF_RADIUS_ARCSEC,
    dry_run: bool = False,
    yes: bool = False,
    abort_on_split_merge: bool = False,
    changed_hashes: set[tuple[str, str, str | None]] | None = None,
    before_write=None,
    verbose: bool = True,
) -> tuple[int, dict[str, int], set[int]]:
    """Incrementally reconcile the objects table for a field.

    *before_write()*, when given, runs immediately before every write (each
    soft-delete of the no-targets path, the apply of the proposals, and the
    field-wide redshift_auto recompute) and may
    raise to stop: `deploy remove` re-checks its deploy lease there, at the
    write boundary rather than before the reads (Codex on #602).

    Args:
        client: Supabase client (service role).
        field: Field name.
        radius: FoF clustering radius in arcseconds.
        dry_run: Print plan without writing.
        yes: Skip interactive split/merge confirmation prompts.
        verbose: Print the fetch steps and the summary table. The full deploy
            passes False and prints one line from the returned stats; errors
            and split/merge details are printed either way.
        changed_hashes: Set of (target_name, grating, filter) keys whose spectrum
            content changed in this deploy. Accepted for call-site
            compatibility and no longer used: reprocessing is not a review
            need; the badge is maintained
            by database triggers on membership.

    Returns:
        (n_clusters, stats_dict, changed_object_ids). The third element is
        the union of object keys (objects.object_id) touched (inserted, revived, updated, split,
        merged-survivor) — useful for downstream consumers like photometry
        deploy that only need to re-process changed objects. Empty on dry_run
        and on no-targets early returns.
    """
    if changed_hashes is None:
        changed_hashes = set()
    say = print if verbose else (lambda *a, **k: None)

    say(f"  Fetching targets for field '{field}'...")
    targets = fetch_field_targets(client, field)
    say(f"    {len(targets)} targets")

    say(f"  Fetching existing objects + membership...")
    existing_objects, members_by_obj, _ = fetch_existing_objects(client, field)
    say(f"    {len(existing_objects)} existing objects ({sum(1 for o in existing_objects if o['is_active'])} active)")

    if not targets:
        if dry_run:
            print("  Dry run: would soft-delete all objects.")
            return 0, {}, set()
        if existing_objects:
            print(f"  No targets remain — soft-deleting {len(existing_objects)} object(s).")
            now = datetime.now(timezone.utc).isoformat()
            for obj in existing_objects:
                if obj.get('is_active'):
                    if before_write is not None:
                        before_write()
                    client.table('objects').update({
                        'is_active': False,
                        'updated_at': now,
                    }).eq('object_id', obj['object_id']).execute()
        return 0, {'soft_deleted': sum(1 for o in existing_objects if o.get('is_active'))}, set()

    say(f"  Fetching spectra metadata...")
    target_names = [t['target_name'] for t in targets]
    spectra_map = fetch_spectra_metadata(client, target_names)
    n_spectra = sum(len(v) for v in spectra_map.values())
    say(f"    {n_spectra} spectra for {len(spectra_map)} targets")

    say(f"  Clustering with radius={radius}\"...")
    groups = cluster_targets(targets, radius)
    say(f"    {len(groups)} clusters")

    proposals = classify(
        groups=groups,
        targets=targets,
        existing_objects=existing_objects,
        members_by_obj=members_by_obj,
        spectra_map=spectra_map,
        changed_hashes=changed_hashes,
    )

    if verbose:
        print_summary(field, proposals, stats=None)

    if dry_run:
        confirm_proposals(proposals, yes=True, dry_run=True)
        return len(groups), {}, set()

    confirm_proposals(
        proposals, yes=yes, dry_run=False,
        abort_on_changes=abort_on_split_merge,
    )

    say(f"  Applying...")
    if before_write is not None:
        before_write()
    stats, changed_ids = apply_proposals(client, field, proposals)

    say(f"  Computing object redshift_auto from member spectra...")
    if before_write is not None:
        before_write()          # a field-wide UPDATE too (Codex on #602)
    n_recomputed = compute_object_redshift_auto(client, field)
    stats['redshift_auto_set'] = n_recomputed
    say(f"    Updated {n_recomputed} objects")

    return len(groups), stats, changed_ids
