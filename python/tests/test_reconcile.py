"""Unit tests for reconcile.classify — focused on correctness of the
split/merge/overlap topology detection that would otherwise silently
corrupt the objects catalog. Also covers file_hash staleness detection
in batch_upsert_spectra."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

from campfire.deploy import reconcile
from campfire.deploy.reconcile import (
    ClusterAggregates,
    Insert,
    Orphan,
    Proposals,
    Rename,
    Split,
    Update,
    apply_proposals,
    classify,
)
from campfire.deploy.supabase import batch_upsert_spectra, update_spectra_zfit_scalars


def _mock_supabase_client(existing_rows: list[dict]) -> MagicMock:
    """Return a Supabase client whose select chain yields ``existing_rows``."""
    client = MagicMock()
    client.table.return_value.upsert.return_value.execute.return_value = MagicMock(data=[])
    (
        client.table.return_value.select.return_value.in_.return_value
        .execute.return_value
    ) = MagicMock(data=existing_rows)
    return client


def _target(target_id: int, target_name: str, ra: float, dec: float,
            object_id: int | None, program: str = 'prog', obs: str = 'obs'):
    return {
        'target_id': target_id,
        'target_name': target_name,
        'ra': ra,
        'dec': dec,
        'object_id': object_id,
        'program_slug': program,
        'observation': obs,
    }


def _obj(object_id: int, object_name: str, ra: float, dec: float, *, active: bool = True):
    return {
        'object_id': object_id,
        'object_name': object_name,
        'field': 'cosmos',
        'ra': ra,
        'dec': dec,
        'is_active': active,
        'redshift_quality': None,
        'last_inspected_at': None,
        'max_snr': None,
        'redshift_inspected': None,
        'redshift_auto': None,
        'last_inspected_by': None,
        'last_data_change_at': None,
        'version': 0,
    }


def test_pure_split_classifies_as_split():
    # A's members {t1,t2,t3} land in two distinct clusters: {t1,t2} and {t3}.
    # No other object contributes. Should be a pure Split, no overlap.
    targets = [
        _target(1, 't1', 150.0, 2.0, 100),
        _target(2, 't2', 150.0, 2.0, 100),
        _target(3, 't3', 150.1, 2.1, 100),
    ]
    groups = [[0, 1], [2]]
    existing = [_obj(100, 'OBJ-A', 150.05, 2.05)]
    members = {100: {'t1', 't2', 't3'}}

    p = classify(
        groups=groups, targets=targets, existing_objects=existing,
        members_by_obj=members, spectra_map={},
        changed_hashes=set(),
    )

    assert len(p.complex_overlaps) == 0
    assert len(p.splits) == 1
    assert p.splits[0].object['object_id'] == 100
    assert p.orphans == []


def test_pure_merge_classifies_as_merge():
    # Two objects A, B whose members collapse into a single cluster.
    targets = [
        _target(1, 't1', 150.0, 2.0, 100),
        _target(2, 't2', 150.0, 2.0, 101),
    ]
    groups = [[0, 1]]
    existing = [
        _obj(100, 'OBJ-A', 150.0, 2.0),
        _obj(101, 'OBJ-B', 150.0, 2.0),
    ]
    members = {100: {'t1'}, 101: {'t2'}}

    p = classify(
        groups=groups, targets=targets, existing_objects=existing,
        members_by_obj=members, spectra_map={},
        changed_hashes=set(),
    )

    assert len(p.complex_overlaps) == 0
    assert len(p.merges) == 1
    assert {o['object_id'] for o in [p.merges[0].survivor] + p.merges[0].losers} == {100, 101}


def test_stale_cross_field_membership_classifies_as_insert():
    # Regression: a target whose object_id FK points to an object that is NOT
    # among the field's existing_objects (a stale / cross-field membership left
    # by a prior bad deploy — e.g. the (0,0) ghost that collapsed every
    # fixed-slit target onto one object in another field). Must be treated as
    # unassigned and classified as an Insert, not KeyError on obj_by_id[oid].
    targets = [_target(1, 't1', 150.0, 2.0, 999999)]  # 999999 lives elsewhere
    groups = [[0]]
    existing: list[dict] = []  # ghost object not fetched for this field
    members: dict[int, set[str]] = {}

    p = classify(
        groups=groups, targets=targets, existing_objects=existing,
        members_by_obj=members, spectra_map={},
        changed_hashes=set(),
    )

    assert len(p.inserts) == 1
    assert p.splits == [] and p.merges == [] and p.complex_overlaps == []
    assert p.orphans == []


def test_split_plus_merge_overlap_is_detected_not_silently_dropped():
    # A splits into clusters X={t1,t4} and Y={t2,t3}. X also absorbs B={t4}.
    # Regression test for the pre-fix bug where merge step skipped X
    # because the split step had already marked it handled, silently
    # orphaning B and losing its inspection state.
    targets = [
        _target(1, 't1', 150.0, 2.0, 100),
        _target(2, 't2', 150.2, 2.2, 100),
        _target(3, 't3', 150.2, 2.2, 100),
        _target(4, 't4', 150.0, 2.0, 101),  # was in B, now clusters with t1
    ]
    groups = [[0, 3], [1, 2]]  # X={t1,t4}, Y={t2,t3}
    existing = [
        _obj(100, 'OBJ-A', 150.1, 2.1),
        _obj(101, 'OBJ-B', 150.0, 2.0),
    ]
    members = {100: {'t1', 't2', 't3'}, 101: {'t4'}}

    p = classify(
        groups=groups, targets=targets, existing_objects=existing,
        members_by_obj=members, spectra_map={},
        changed_hashes=set(),
    )

    # Must be surfaced as a complex_overlap, NOT as a pure split with B orphaned.
    assert len(p.complex_overlaps) == 1
    ov = p.complex_overlaps[0]
    assert ov.split_source['object_id'] == 100
    assert [s['object_id'] for s in ov.merge_sources] == [101]
    # And critically, B must NOT be silently orphaned.
    assert all(o.object['object_id'] != 101 for o in p.orphans)
    # The split should NOT be double-recorded either.
    assert len(p.splits) == 0
    assert len(p.merges) == 0


def test_batch_upsert_spectra_flags_null_to_hash_as_reprocessed():
    # Regression for the pre-fix bug where `old_hash is not None` gated the
    # "reprocessed" signal, so a row with pre-rollout NULL hash would be
    # silently treated as clean on its first re-upload with a real hash.
    client = _mock_supabase_client(
        [{'target_name': 't1', 'grating': 'prism', 'file_hash': None}]
    )
    _, changed = batch_upsert_spectra(
        client,
        [{'target_name': 't1', 'grating': 'prism', 'file_hash': 'sha256:A'}],
    )
    assert changed == {('t1', 'prism', 'CLEAR')}


def test_batch_upsert_spectra_does_not_flag_brand_new_row():
    client = _mock_supabase_client([])
    _, changed = batch_upsert_spectra(
        client,
        [{'target_name': 't1', 'grating': 'prism', 'file_hash': 'sha256:A'}],
    )
    assert changed == set()


def test_batch_upsert_spectra_does_not_flag_unchanged_hash():
    client = _mock_supabase_client(
        [{'target_name': 't1', 'grating': 'prism', 'file_hash': 'sha256:A'}]
    )
    _, changed = batch_upsert_spectra(
        client,
        [{'target_name': 't1', 'grating': 'prism', 'file_hash': 'sha256:A'}],
    )
    assert changed == set()


def test_batch_upsert_spectra_flags_hash_change():
    client = _mock_supabase_client(
        [{'target_name': 't1', 'grating': 'prism', 'file_hash': 'sha256:A'}]
    )
    _, changed = batch_upsert_spectra(
        client,
        [{'target_name': 't1', 'grating': 'prism', 'file_hash': 'sha256:B'}],
    )
    assert changed == {('t1', 'prism', 'CLEAR')}


# P0c: the science hash decides "changed" when both sides carry one.

def test_batch_upsert_spectra_same_science_hash_is_not_a_change():
    # A rerun that only rewrote volatile header cards moves file_hash but not
    # science_hash: the object must not be flagged reprocessed.
    client = _mock_supabase_client(
        [{'target_name': 't1', 'grating': 'prism', 'file_hash': 'sha256:A', 'science_hash': 'sha256:S'}]
    )
    _, changed = batch_upsert_spectra(
        client,
        [{'target_name': 't1', 'grating': 'prism', 'file_hash': 'sha256:B', 'science_hash': 'sha256:S'}],
    )
    assert changed == set()


def test_batch_upsert_spectra_science_hash_change_is_a_change():
    client = _mock_supabase_client(
        [{'target_name': 't1', 'grating': 'prism', 'file_hash': 'sha256:A', 'science_hash': 'sha256:S'}]
    )
    _, changed = batch_upsert_spectra(
        client,
        [{'target_name': 't1', 'grating': 'prism', 'file_hash': 'sha256:A', 'science_hash': 'sha256:T'}],
    )
    assert changed == {('t1', 'prism', 'CLEAR')}


def test_batch_upsert_spectra_falls_back_to_file_hash_without_a_science_hash():
    # Existing row predates P0b (no science hash): the whole-file rule applies.
    client = _mock_supabase_client(
        [{'target_name': 't1', 'grating': 'prism', 'file_hash': 'sha256:A', 'science_hash': None},
         {'target_name': 't2', 'grating': 'prism', 'file_hash': 'sha256:A', 'science_hash': None}]
    )
    _, changed = batch_upsert_spectra(
        client,
        [{'target_name': 't1', 'grating': 'prism', 'file_hash': 'sha256:B', 'science_hash': 'sha256:S'},
         {'target_name': 't2', 'grating': 'prism', 'file_hash': 'sha256:A', 'science_hash': 'sha256:S'}],
    )
    assert changed == {('t1', 'prism', 'CLEAR')}
    # ...and symmetrically when the NEW record lacks one (summary without the column).
    client = _mock_supabase_client(
        [{'target_name': 't1', 'grating': 'prism', 'file_hash': 'sha256:A', 'science_hash': 'sha256:S'}]
    )
    _, changed = batch_upsert_spectra(
        client,
        [{'target_name': 't1', 'grating': 'prism', 'file_hash': 'sha256:B'}],
    )
    assert changed == {('t1', 'prism', 'CLEAR')}


def test_update_spectra_zfit_scalars_updates_only_the_scalars_per_row():
    # A plain UPDATE per spectrum (resolved to its id), never an upsert: a
    # partial upsert trips the NOT NULL columns (fits_path, ...) before ON CONFLICT.
    client = _mock_supabase_client([{'spectrum_id': 7, 'target_name': 't1', 'grating': 'prism', 'filter': 'CLEAR'}])
    n = update_spectra_zfit_scalars(client, [{
        'target_name': 't1', 'grating': 'prism', 'filter': 'CLEAR',
        'redshift_auto': 2.75, 'chi2_min': 41.25, 'confidence': 87.5,
    }])
    assert n == 1
    client.table.return_value.select.return_value.in_.assert_called_once_with('target_name', ['t1'])
    table = client.table.return_value
    table.update.assert_called_once_with(
        {'redshift_auto': 2.75, 'chi2_min': 41.25, 'confidence': 87.5},
    )
    table.update.return_value.eq.assert_called_once_with('spectrum_id', 7)
    table.update.return_value.eq.return_value.execute.assert_called_once_with()
    table.upsert.assert_not_called()


def test_update_spectra_zfit_scalars_writes_nothing_if_a_spectrum_row_is_missing():
    # The existence check is per spectrum: a target with only a prism row
    # must not accept a g395m patch, which would insert a stub.
    client = _mock_supabase_client([{'spectrum_id': 7, 'target_name': 't1', 'grating': 'prism', 'filter': 'CLEAR'}])
    with pytest.raises(RuntimeError, match='matched 0 spectra rows for t1/g395m/F290LP'):
        update_spectra_zfit_scalars(client, [
            {'target_name': 't1', 'grating': 'prism',
             'redshift_auto': 1.0, 'chi2_min': 1.0, 'confidence': 1.0},
            {'target_name': 't1', 'grating': 'g395m',
             'redshift_auto': None, 'chi2_min': None, 'confidence': None},
        ])
    client.table.return_value.update.assert_not_called()


def test_update_spectra_zfit_scalars_picks_the_filter():
    # #683: G140M/F070LP and G140M/F100LP of one target are two rows; the
    # patch for one never lands on the other.
    client = _mock_supabase_client([
        {'spectrum_id': 1, 'target_name': 't1', 'grating': 'G140M', 'filter': 'F070LP'},
        {'spectrum_id': 2, 'target_name': 't1', 'grating': 'G140M', 'filter': 'F100LP'},
    ])
    update_spectra_zfit_scalars(client, [{
        'target_name': 't1', 'grating': 'G140M', 'filter': 'F100LP',
        'redshift_auto': 2.0, 'chi2_min': 1.0, 'confidence': 1.0,
    }])
    client.table.return_value.update.return_value.eq.assert_called_once_with('spectrum_id', 2)


def test_batch_upsert_spectra_keys_on_the_filter():
    # Two filters of one grating are two spectra: only the re-reduced one is
    # flagged, and the upsert conflicts on (target_name, grating, filter).
    client = _mock_supabase_client([
        {'target_name': 't1', 'grating': 'G140M', 'filter': 'F070LP', 'file_hash': 'sha256:A'},
        {'target_name': 't1', 'grating': 'G140M', 'filter': 'F100LP', 'file_hash': 'sha256:B'},
    ])
    _, changed = batch_upsert_spectra(client, [
        {'target_name': 't1', 'grating': 'G140M', 'filter': 'F070LP', 'file_hash': 'sha256:A'},
        {'target_name': 't1', 'grating': 'G140M', 'filter': 'F100LP', 'file_hash': 'sha256:C'},
    ])
    assert changed == {('t1', 'G140M', 'F100LP')}
    assert client.table.return_value.upsert.call_args.kwargs['on_conflict'] == 'target_name,grating,filter'


def test_batch_upsert_spectra_refuses_a_record_without_a_filter():
    client = _mock_supabase_client([])
    with pytest.raises(ValueError, match='without a NIRSpec filter'):
        batch_upsert_spectra(client, [{'target_name': 't1', 'grating': 'G140M', 'file_hash': 'sha256:A'}])
    client.table.return_value.upsert.assert_not_called()


def test_fetch_spectrum_ids_resolves_a_missing_filter_only_when_unambiguous():
    from campfire.deploy.supabase import fetch_spectrum_ids
    client = _mock_supabase_client([
        {'spectrum_id': 1, 'target_name': 't1', 'grating': 'G140M', 'filter': 'F070LP'},
        {'spectrum_id': 2, 'target_name': 't1', 'grating': 'G140M', 'filter': 'F100LP'},
        {'spectrum_id': 3, 'target_name': 't2', 'grating': 'G140M', 'filter': 'F100LP'},
    ])
    ids = fetch_spectrum_ids(client, [
        ('t1', 'G140M', 'F100LP'), ('t1', 'G140M', None), ('t2', 'G140M', None),
    ])
    assert ids == {('t1', 'G140M', 'F100LP'): 2, ('t2', 'G140M', None): 3}


def test_update_spectra_zfit_scalars_empty_is_a_noop():
    client = _mock_supabase_client([])
    assert update_spectra_zfit_scalars(client, []) == 0
    client.table.assert_not_called()


def test_unchanged_1to1_match_is_skipped_not_updated():
    # Regression: a 1:1 match whose aggregates equal the existing object's
    # stored aggregates and whose membership is unchanged must NOT be added
    # to proposals.updates. Otherwise every reconcile run rewrites every
    # object and bumps updated_at, which bloats incremental sync cursors
    # downstream.
    targets = [_target(1, 't1', 150.0, 2.0, 100)]
    groups = [[0]]
    obj = _obj(100, 'OBJ-A', 150.0, 2.0)
    obj.update({
        'n_targets': 1, 'n_spectra': 0,
        'programs': ['prog'], 'gratings': [], 'observations': ['obs'],
        'max_snr': None, 'max_exposure_time': None,
    })
    # object_name has to match the IAU name build_cluster_aggregates() will
    # generate from the centroid, since that is one of the compared fields.
    from campfire.deploy.objects import generate_iau_name
    obj['object_name'] = generate_iau_name(150.0, 2.0)

    p = classify(
        groups=groups, targets=targets, existing_objects=[obj],
        members_by_obj={100: {'t1'}}, spectra_map={},
        changed_hashes=set(),
    )

    assert p.unchanged == 1
    assert p.updates == []
    assert p.inserts == []


def test_changed_aggregates_still_classified_as_update():
    # Flip side of the skip: if the aggregates differ (e.g. stored n_spectra
    # is stale), the cluster must be appended to proposals.updates so the
    # row gets rewritten. Guards against the skip-helper being too permissive.
    targets = [_target(1, 't1', 150.0, 2.0, 100)]
    groups = [[0]]
    obj = _obj(100, 'OBJ-A', 150.0, 2.0)
    obj.update({
        'n_targets': 1, 'n_spectra': 5,  # stale — cluster has 0 spectra
        'programs': ['prog'], 'gratings': [], 'observations': ['obs'],
        'max_snr': None, 'max_exposure_time': None,
    })
    from campfire.deploy.objects import generate_iau_name
    obj['object_name'] = generate_iau_name(150.0, 2.0)

    p = classify(
        groups=groups, targets=targets, existing_objects=[obj],
        members_by_obj={100: {'t1'}}, spectra_map={},
        changed_hashes=set(),
    )

    assert p.unchanged == 0
    assert len(p.updates) == 1


def test_inactive_1to1_match_is_not_skipped():
    # Inactive 1:1 matches need a reactivation write; they must always
    # land on proposals.updates regardless of aggregate equality.
    targets = [_target(1, 't1', 150.0, 2.0, 100)]
    groups = [[0]]
    obj = _obj(100, 'OBJ-A', 150.0, 2.0, active=False)
    obj.update({
        'n_targets': 1, 'n_spectra': 0,
        'programs': ['prog'], 'gratings': [], 'observations': ['obs'],
        'max_snr': None, 'max_exposure_time': None,
    })
    from campfire.deploy.objects import generate_iau_name
    obj['object_name'] = generate_iau_name(150.0, 2.0)

    p = classify(
        groups=groups, targets=targets, existing_objects=[obj],
        members_by_obj={100: {'t1'}}, spectra_map={},
        changed_hashes=set(),
    )

    assert p.unchanged == 0
    assert len(p.updates) == 1


def _agg(object_name='J1', ra=150.0, dec=2.0,
         member_ids=(1,), member_names=('t1',)):
    return ClusterAggregates(
        object_name=object_name, ra=ra, dec=dec,
        n_targets=len(member_ids), n_spectra=0,
        programs=['prog'], gratings=[], observations=['obs'],
        max_snr=None, max_exposure_time=None,
        member_target_ids=list(member_ids),
        member_target_names=set(member_names),
    )


def test_apply_proposals_rpc_payload_and_parse():
    # Deploy-path apply (no splits/merges) must go through the atomic RPC,
    # send the member target keys inside each element as member_target_db_ids
    # (so the FK assignment shares the transaction), drop the non-serializable
    # member_target_names set, and parse the returned id maps into
    # (stats, changed_ids).
    proposals = Proposals(
        inserts=[Insert(cluster_idx=0,
                        aggregates=_agg('JINS', member_ids=(10, 11),
                                        member_names=('t10', 't11')))],
        updates=[Update(cluster_idx=1, object={'object_id': 500, 'is_active': True},
                        aggregates=_agg('JUPD', member_ids=(20,),
                                        member_names=('t20',)))],
        orphans=[Orphan(object={'object_id': 900})],
    )

    client = MagicMock()
    client.rpc.return_value.execute.return_value = MagicMock(data={
        'insert_id_map': {'JINS': 1001},
        'revived_ids': [],
        'updated_ids': [500],
        'inserted_count': 1,
        'revived_count': 0,
        'updated_count': 1,
        'reactivated_count': 0,
        'orphaned_count': 1,
        'target_fks_set': 3,
    })

    stats, changed = apply_proposals(client, 'egs', proposals)

    name, params = client.rpc.call_args[0]
    assert name == 'apply_object_reconciliation'
    assert params['p_field'] == 'egs'
    assert params['p_orphan_ids'] == [900]
    ins = params['p_inserts'][0]
    assert ins['object_name'] == 'JINS'
    assert 'object_id' not in ins          # an insert has no key yet
    assert ins['member_target_db_ids'] == [10, 11]
    assert 'member_target_names' not in ins
    upd = params['p_updates'][0]
    assert upd['object_id'] == 500 and upd['object_name'] == 'JUPD'
    assert 'staleness_reason' not in upd   # P3: the badge is trigger-maintained
    assert upd['reactivate'] is False

    assert stats['inserted'] == 1
    assert stats['updated'] == 1
    assert stats['soft_deleted'] == 1
    assert stats['target_fks_set'] == 3
    assert not any(k.startswith('staleness_') for k in stats)
    # changed_ids = inserted ∪ revived ∪ updated (orphans excluded).
    assert changed == {1001, 500}


def test_apply_proposals_rpc_reactivate_flag_for_inactive_update():
    # An inactive 1:1 match carries reactivate=True so the RPC flips is_active.
    proposals = Proposals(
        updates=[Update(cluster_idx=0, object={'object_id': 7, 'is_active': False},
                        aggregates=_agg('JX'))],
    )
    client = MagicMock()
    client.rpc.return_value.execute.return_value = MagicMock(data={
        'insert_id_map': {}, 'revived_ids': [], 'updated_ids': [7],
        'reactivated_count': 1, 'orphaned_count': 0, 'target_fks_set': 1,
    })

    _stats, changed = apply_proposals(client, 'egs', proposals)

    assert client.rpc.call_args[0][1]['p_updates'][0]['reactivate'] is True
    assert changed == {7}


def test_apply_proposals_dispatches_to_legacy_when_splits_present():
    # Splits/merges keep the legacy Python apply (photometry/list migration);
    # they must NOT hit the atomic RPC path.
    proposals = Proposals(
        splits=[Split(object={'object_id': 1, 'ra': 150.0, 'dec': 2.0},
                      daughters=[_agg('JD1'), _agg('JD2')],
                      daughter_cluster_indices=[0, 1],
                      inheritor_index=0)],
    )
    client = MagicMock()
    with patch.object(reconcile, '_apply_proposals_legacy',
                      return_value=({'split': 1}, {1})) as legacy, \
            patch.object(reconcile, '_apply_proposals_rpc') as rpc:
        stats, _changed = apply_proposals(client, 'egs', proposals)

    legacy.assert_called_once()
    rpc.assert_not_called()
    assert stats == {'split': 1}


def test_apply_proposals_empty_skips_rpc():
    client = MagicMock()
    stats, changed = apply_proposals(client, 'egs', Proposals())
    client.rpc.assert_not_called()
    assert stats == {}
    assert changed == set()


def test_independent_split_and_merge_both_apply():
    # A → {X, Y} (split), Z ← {B, C} (merge). No cluster overlap.
    targets = [
        _target(1, 't1', 150.0, 2.0, 100),
        _target(2, 't2', 150.3, 2.3, 100),
        _target(3, 't3', 151.0, 3.0, 101),
        _target(4, 't4', 151.0, 3.0, 102),
    ]
    groups = [[0], [1], [2, 3]]  # X={t1}, Y={t2}, Z={t3,t4}
    existing = [
        _obj(100, 'OBJ-A', 150.15, 2.15),
        _obj(101, 'OBJ-B', 151.0, 3.0),
        _obj(102, 'OBJ-C', 151.0, 3.0),
    ]
    members = {100: {'t1', 't2'}, 101: {'t3'}, 102: {'t4'}}

    p = classify(
        groups=groups, targets=targets, existing_objects=existing,
        members_by_obj=members, spectra_map={},
        changed_hashes=set(),
    )

    assert len(p.complex_overlaps) == 0
    assert len(p.splits) == 1
    assert p.splits[0].object['object_id'] == 100
    assert len(p.merges) == 1


# ---------------------------------------------------------------------------
# IAU-name collisions with inactive objects
# ---------------------------------------------------------------------------


def test_update_taking_an_inactive_objects_name_renames_the_inactive_one():
    # GOODS-S incident: a new member shifts A's centroid so its IAU name
    # becomes the one held by an inactive, memberless ghost. objects.object_name
    # is unique, so the ghost moves to <name>_1 and A takes the clean name.
    from campfire.deploy.objects import generate_iau_name
    new_name = generate_iau_name(150.0, 2.0)
    targets = [
        _target(1, 't1', 150.0, 2.0, 100),
        _target(2, 't2', 150.0, 2.0, None),
    ]
    existing = [
        _obj(100, 'OBJ-A', 150.00001, 2.00001),
        _obj(200, new_name, 150.0, 2.0, active=False),
    ]

    p = classify(
        groups=[[0, 1]], targets=targets, existing_objects=existing,
        members_by_obj={100: {'t1'}}, spectra_map={}, changed_hashes=set(),
    )

    assert [u.object['object_id'] for u in p.updates] == [100]
    assert p.updates[0].aggregates.object_name == new_name
    assert [(r.object['object_id'], r.new_object_name) for r in p.renames] == [
        (200, f'{new_name}_1'),
    ]


def test_rename_suffix_skips_names_already_taken():
    from campfire.deploy.objects import generate_iau_name
    new_name = generate_iau_name(150.0, 2.0)
    targets = [_target(1, 't1', 150.0, 2.0, 100)]
    existing = [
        _obj(100, 'OBJ-A', 150.00001, 2.00001),
        _obj(200, new_name, 150.0, 2.0, active=False),
        _obj(201, f'{new_name}_1', 150.0, 2.0, active=False),
    ]

    p = classify(
        groups=[[0]], targets=targets, existing_objects=existing,
        members_by_obj={100: {'t1'}}, spectra_map={}, changed_hashes=set(),
    )

    assert [(r.object['object_id'], r.new_object_name) for r in p.renames] == [
        (200, f'{new_name}_2'),
    ]


def test_orphan_holding_the_name_is_renamed():
    # An orphan is soft-deleted in the same apply, so it also ends inactive.
    from campfire.deploy.objects import generate_iau_name
    new_name = generate_iau_name(150.0, 2.0)
    targets = [_target(1, 't1', 150.0, 2.0, 100)]
    existing = [
        _obj(100, 'OBJ-A', 150.00001, 2.00001),
        _obj(300, new_name, 150.0, 2.0),  # active, no members left
    ]

    p = classify(
        groups=[[0]], targets=targets, existing_objects=existing,
        members_by_obj={100: {'t1'}}, spectra_map={}, changed_hashes=set(),
    )

    assert [o.object['object_id'] for o in p.orphans] == [300]
    assert [(r.object['object_id'], r.new_object_name) for r in p.renames] == [
        (300, f'{new_name}_1'),
    ]


def test_insert_matching_an_inactive_name_is_not_renamed():
    # Inserts re-adopt the holder row via the RPC's ON CONFLICT upsert
    # (ghost recovery); renaming the holder would defeat that.
    from campfire.deploy.objects import generate_iau_name
    name = generate_iau_name(150.0, 2.0)
    targets = [_target(1, 't1', 150.0, 2.0, None)]
    existing = [_obj(200, name, 151.0, 3.0, active=False)]  # too far to revive

    p = classify(
        groups=[[0]], targets=targets, existing_objects=existing,
        members_by_obj={}, spectra_map={}, changed_hashes=set(),
    )

    assert len(p.inserts) == 1
    assert p.renames == []


def test_apply_proposals_renames_before_the_rpc():
    proposals = Proposals(
        updates=[Update(cluster_idx=0, object={'object_id': 100, 'is_active': True},
                        aggregates=_agg('JNEW'))],
        renames=[Rename(object={'object_id': 200, 'object_name': 'JNEW'},
                        new_object_name='JNEW_1')],
    )
    client = MagicMock()
    client.rpc.return_value.execute.return_value = MagicMock(data={
        'insert_id_map': {}, 'revived_ids': [], 'updated_ids': [100],
    })

    apply_proposals(client, 'goods-s', proposals)

    upd = client.table.return_value.update
    assert upd.call_args[0][0]['object_name'] == 'JNEW_1'
    upd.return_value.eq.assert_called_with('object_id', 200)
    names = [c[0] for c in client.mock_calls if c[0] in ('table().update().eq().execute', 'rpc')]
    assert names.index('table().update().eq().execute') < names.index('rpc')


def test_last_bit_centroid_difference_is_unchanged():
    # Float round-trip noise in the stored centroid must not cause a rewrite.
    from campfire.deploy.objects import generate_iau_name
    targets = [_target(1, 't1', 53.1804862, -27.805654, 100)]
    obj = _obj(100, generate_iau_name(53.1804862, -27.805654),
               53.180486200000004, -27.805653999995)
    obj.update({
        'n_targets': 1, 'n_spectra': 0,
        'programs': ['prog'], 'gratings': [], 'observations': ['obs'],
        'max_snr': None, 'max_exposure_time': None,
    })

    p = classify(
        groups=[[0]], targets=targets, existing_objects=[obj],
        members_by_obj={100: {'t1'}}, spectra_map={}, changed_hashes=set(),
    )

    assert p.unchanged == 1
    assert p.updates == []
