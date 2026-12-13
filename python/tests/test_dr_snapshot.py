"""The snapshot of a release (campfire/dr_snapshot.py): built in the database,
dumped to files, restored from them."""
import gzip
import io
import json

import pytest

from campfire import dr_snapshot
from campfire.dr_snapshot import SnapshotError, dump_index_key, read_dump_table

from ._localdb import requires_local_db, run_sql
from .test_dr_index import CLAIMS, PsqlClient, _query

TABLES = [
    {'name': 'spectra', 'key': ['id'], 'rows': 3, 'columns': [{'name': 'id', 'type': 'integer'}, {'name': 'program_slug', 'type': 'text'}]},
    {'name': 'programs', 'key': ['slug'], 'rows': 1, 'columns': [{'name': 'slug', 'type': 'text'}]},
]
ROWS = {'spectra': [{'id': 1, 'program_slug': 'a'}, {'id': 2, 'program_slug': 'a'}, {'id': 3, 'program_slug': 'é'}],
        'programs': [{'slug': 'a'}]}


class Bucket:
    def __init__(self):
        self.objects = {}

    def put_object(self, Bucket, Key, Body, **kw):
        self.objects[Key] = Body

    def get_object(self, Bucket, Key):
        return {'Body': io.BytesIO(self.objects[Key])}


class FakeClient:
    def __init__(self, registry=None):
        self.calls, self.registry = [], registry

    def rpc(self, name, params):
        self.calls.append((name, params))
        if name == 'dr_snapshot_describe':
            data = TABLES
        elif name == 'dr_snapshot_dump_page':
            data = ROWS[params['p_table']][params['p_offset']:params['p_offset'] + params['p_limit']]
        else:
            data = {'dr_index_drop': ['snap_t'], 'dr_snapshot_build': {'tag': 't', 'schema': 'snap_t', 'rows': {'spectra': 3}}}.get(name, 'ok')
        return type('R', (), {'execute': lambda self: type('D', (), {'data': data})()})()

    def table(self, name):
        q = type('Q', (), {})()
        for m in ('select', 'eq', 'limit'):
            setattr(q, m, lambda *a, _q=q, **k: _q)
        q.execute = lambda: type('D', (), {'data': [self.registry] if self.registry else []})()
        return q


def test_build_leaves_a_sealed_snapshot_alone_unless_rebuilding():
    sealed = {'schema_name': 'snap_t', 'state': 'sealed', 'tables': [{'name': 'spectra', 'rows': 3}]}
    client = FakeClient(sealed)
    assert dr_snapshot.build_snapshot(client, 't') == {'tag': 't', 'schema': 'snap_t', 'current': True, 'rows': {'spectra': 3}}
    assert client.calls == []
    dr_snapshot.build_snapshot(client, 't', rebuild=True)
    assert [c[0] for c in client.calls] == ['dr_index_drop', 'dr_snapshot_build']
    client = FakeClient(None)
    dr_snapshot.build_snapshot(client, 't')
    assert [c[0] for c in client.calls] == ['dr_snapshot_build']


def test_a_snapshot_of_an_earlier_freeze_is_rebuilt():
    # the fake answers every table with one row, so it stands for the registry
    # row (its `source`) and the release row (its `frozen_at`) at once
    sealed = {'schema_name': 'snap_t', 'state': 'sealed', 'tables': [{'name': 'spectra', 'rows': 3}],
              'source': {'from': 'frozen rows', 'frozen_at': '2026-12-01T10:00:00+00:00'}}
    # the same freeze, however the two timestamps are written: left alone
    client = FakeClient({**sealed, 'frozen_at': '2026-12-01T10:00:00.000000Z'})
    assert dr_snapshot.build_snapshot(client, 't')['current'] is True and client.calls == []
    # the release was re-frozen since: the snapshot holds rows it no longer has
    client = FakeClient({**sealed, 'frozen_at': '2026-12-02T09:00:00+00:00'})
    assert 'current' not in dr_snapshot.build_snapshot(client, 't')
    assert [c[0] for c in client.calls] == ['dr_index_drop', 'dr_snapshot_build']
    # one restored from its dump records no freeze: never judged stale
    client = FakeClient({**sealed, 'source': {'from': 'dump'}, 'frozen_at': '2026-12-02T09:00:00+00:00'})
    assert dr_snapshot.build_snapshot(client, 't')['current'] is True and client.calls == []


def test_the_dump_holds_every_row_is_deterministic_and_private():
    bucket = Bucket()
    client = FakeClient()
    record = dr_snapshot.dump_snapshot(client, bucket, 'data', 't', page_rows=2)
    assert set(record['tables']) == {'spectra', 'programs'} and record['tables']['spectra']['rows'] == 3
    # never under the public pool: it holds proprietary rows
    assert all(k.startswith('dr/t/snapshot/') for k in bucket.objects)
    key = record['tables']['spectra']['storage_key']
    header, rows = read_dump_table(bucket.objects[key], record['tables']['spectra']['sha256'])
    assert header == {'table': 'spectra', 'key': ['id'], 'rows': 3, 'columns': TABLES[0]['columns']} and rows == ROWS['spectra']
    assert json.loads(bucket.objects[dump_index_key('t')]) == record
    recorded = [p for n, p in client.calls if n == 'dr_snapshot_dump_set'][0]['p_dump']
    assert recorded['spectra'] == {'storage_key': key, 'sha256': record['tables']['spectra']['sha256'], 'rows': 3}
    # the same snapshot dumps to the same bytes and keys
    again = Bucket()
    assert dr_snapshot.dump_snapshot(FakeClient(), again, 'data', 't', page_rows=500) == record and again.objects == bucket.objects


def test_a_dump_that_misses_rows_is_refused():
    client = FakeClient()
    short = dict(ROWS)
    try:
        ROWS['spectra'] = ROWS['spectra'][:2]
        with pytest.raises(SnapshotError, match='read 2 rows'):
            dr_snapshot.dump_snapshot(client, Bucket(), 'data', 't')
    finally:
        ROWS.update(short)


def test_restore_checks_the_files_and_loads_then_seals():
    bucket = Bucket()
    record = dr_snapshot.dump_snapshot(FakeClient(), bucket, 'data', 't')
    client = FakeClient()
    dr_snapshot.restore_snapshot(client, bucket, 'data', 't', load_rows=2)
    names = [c[0] for c in client.calls]
    assert names[0] == 'dr_snapshot_restore_begin' and names[-2:] == ['dr_snapshot_restore_seal', 'dr_snapshot_dump_set']
    begin = client.calls[0][1]
    assert [t['name'] for t in begin['p_tables']] == ['spectra', 'programs'] and begin['p_tables'][0]['columns'] == TABLES[0]['columns']
    loads = [p for n, p in client.calls if n == 'dr_index_load']
    assert all(p['p_kind'] == 'snapshot' and len(p['p_rows']) <= 2 for p in loads)
    assert [r for p in loads if p['p_table'] == 'spectra' for r in p['p_rows']] == ROWS['spectra']
    # a file that is not the one recorded, or that holds another table, stops the restore before anything is created
    key = record['tables']['spectra']['storage_key']
    good = bucket.objects[key]
    bucket.objects[key] = gzip.compress(b'{"table":"spectra","rows":0}\n')
    client = FakeClient()
    with pytest.raises(SnapshotError, match='recorded hash'):
        dr_snapshot.restore_snapshot(client, bucket, 'data', 't')
    assert client.calls == []
    bucket.objects[key] = good
    del bucket.objects[dump_index_key('t')]
    with pytest.raises(SnapshotError, match='no snapshot dump'):
        dr_snapshot.restore_snapshot(FakeClient(), bucket, 'data', 't')


def test_read_dump_table_checks_the_row_count():
    data = gzip.compress(b'{"table":"t","rows":2}\n{"a":1}\n')
    with pytest.raises(SnapshotError, match='holds 1 rows'):
        read_dump_table(data)
    with pytest.raises(SnapshotError, match='empty'):
        read_dump_table(gzip.compress(b''))


# ---------------------------------------------------------------------------
# Against a local database: the seed release's snapshot is built, dumped,
# dropped and restored to the same rows.
# ---------------------------------------------------------------------------
TAG, SCHEMA = 'DR-seed', 'snap_dr_seed'


class DbClient(PsqlClient):
    def table(self, name):
        assert name == 'dr_index_schemas'
        rows = json.loads(_query(f"SELECT coalesce(json_agg(t), '[]') FROM (SELECT * FROM dr_index_schemas WHERE tag = '{TAG}' AND kind = 'snapshot') t;"))
        q = type('Q', (), {})()
        for m in ('select', 'eq', 'limit'):
            setattr(q, m, lambda *a, _q=q, **k: _q)
        q.execute = lambda: type('D', (), {'data': rows})()
        return q


def _content():
    names = _query(f"SELECT string_agg(tablename, ',' ORDER BY tablename) FROM pg_tables WHERE schemaname = '{SCHEMA}';").split(',')
    return {n: _query(f"SELECT md5(coalesce(string_agg(t::text, E'\\n' ORDER BY t::text), '')) || ' ' || count(*) FROM {SCHEMA}.{n} t;")
            for n in names}


@requires_local_db
def test_the_seed_snapshot_dumps_and_restores_to_the_same_rows():
    if _query(f"SELECT count(*) FROM dr_spectra WHERE tag = '{TAG}';") == '0':
        pytest.skip('the local database has no frozen DR-seed')
    client, bucket = DbClient(), Bucket()
    had = _query(f"SELECT count(*) FROM dr_index_schemas WHERE tag = '{TAG}' AND kind = 'snapshot';") != '0'
    try:
        built = dr_snapshot.build_snapshot(client, TAG, rebuild=True)
        assert built['schema'] == SCHEMA and len(built['rows']) == 9 and built['rows']['shutters'] > 0
        # a release and its proprietary data carry no photometry
        assert not {'catalog_matches', 'photometry'} & set(built['rows'])
        first = _content()
        assert int(first['spectra'].split()[1]) == int(_query(f"SELECT count(*) FROM dr_spectra WHERE tag = '{TAG}';"))
        record = dr_snapshot.dump_snapshot(client, bucket, 'data', TAG, page_rows=50)
        # the dump holds the nine catalog tables; the per-program rows and
        # mismatches are derived from them when the restore seals
        derived = {'object_program_aggregates', 'object_aggregate_mismatches'}
        assert set(first) - set(record['tables']) == derived
        assert {n: t['rows'] for n, t in record['tables'].items()} == {n: int(v.split()[1]) for n, v in first.items() if n not in derived}
        assert dr_snapshot.drop_snapshot(client, TAG) == [SCHEMA]
        assert _query(f"SELECT count(*) FROM pg_namespace WHERE nspname = '{SCHEMA}';") == '0'
        dr_snapshot.restore_snapshot(client, bucket, 'data', TAG, load_rows=50)
        assert _content() == first
        # sealed again, with its rules: a signed-out role is refused, a write is rejected
        refused = run_sql(f"BEGIN; SET LOCAL ROLE anon; SELECT count(*) FROM {SCHEMA}.spectra;")
        assert refused.returncode != 0 and 'permission denied' in refused.stderr
        refused = run_sql(f"DELETE FROM {SCHEMA}.spectra;")
        assert refused.returncode != 0 and 'sealed data release' in refused.stderr
        # one policy per table: the nine and the two derived ones
        assert _query(f"SELECT count(*) FROM pg_policies WHERE schemaname = '{SCHEMA}';") == '11'
    finally:
        if not had:
            run_sql(CLAIMS + f"SELECT dr_index_drop_internal('{TAG}', 'snapshot');\n")
