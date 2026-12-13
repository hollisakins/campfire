"""The database index of a release (campfire/dr_index.py): read from the
release's own files, loaded into a schema of its own, rebuildable."""
import io
import json
import tarfile

import pytest

from campfire import dr_index
from campfire.dr_index import IndexBuildError, index_tables, load_index, parse_ecsv

from . import golden
from ._localdb import requires_local_db, run_sql


def golden_members(model='spectroscopy'):
    tree = golden.ROOT / model
    return {p.relative_to(tree).as_posix(): p.read_bytes() for p in tree.rglob('*') if p.is_file()}


ECSV = '''# %ECSV 1.0
# ---
# delimiter: ','
# datatype:
# - {"name":"id","datatype":"int64","description":"The key."}
# - {"name":"name","datatype":"string"}
# - {"name":"z","unit":"","datatype":"float64"}
# - {"name":"ok","datatype":"bool"}
# meta: {"release":"t"}
# schema: astropy-2.0
id,name,z,ok
1,"a, b",1.5,True
2,,nan,
3," c ""q""",-inf,False
'''


def test_parse_ecsv_reads_the_declarations_and_the_cells():
    columns, rows = parse_ecsv(ECSV)
    assert [(c['name'], c['datatype']) for c in columns] == [('id', 'int64'), ('name', 'string'), ('z', 'float64'), ('ok', 'bool')]
    assert columns[0]['description'] == 'The key.'
    assert rows == [['1', 'a, b', '1.5', 'True'], ['2', '', 'nan', ''], ['3', ' c "q"', '-inf', 'False']]


@pytest.mark.parametrize('text, why', [
    ('id\n1\n', 'not an ECSV'),
    (ECSV.replace("delimiter: ','", "delimiter: ' '"), 'comma-delimited'),
    (ECSV.replace('id,name,z,ok\n', 'id,name,ok,z\n'), 'column names'),
    (ECSV.replace('2,,nan,\n', '2,,nan\n'), 'fields'),
    (ECSV.replace('{"name":"name","datatype":"string"}', '{name: name}'), 'unreadable column'),
])
def test_parse_ecsv_refuses_what_it_does_not_understand(text, why):
    with pytest.raises(IndexBuildError, match=why):
        parse_ecsv(text)


def test_values_missing_is_null_lists_split_non_finite_kept():
    v = dr_index._value
    assert v('', 'int64') is None and v('', 'string') is None and v('', 'list') is None and v('', 'bool') is None
    assert v('12', 'int64') == 12 and v('1.5', 'float64') == 1.5
    assert (v('nan', 'float64'), v('inf', 'float64'), v('-inf', 'float64')) == ('NaN', 'Infinity', '-Infinity')
    assert v('True', 'bool') is True and v('False', 'bool') is False
    assert v('glass,ceers', 'list') == ['glass', 'ceers'] and v('PRISM', 'list') == ['PRISM']
    # a typed list holds its element type; a timestamp is its ISO text
    assert v('12,13', 'list<int64>') == [12, 13] and v('1.5,nan', 'list<float64>') == [1.5, 'NaN']
    assert v('a,b', 'list<string>') == ['a', 'b'] and v('', 'list<int64>') is None
    assert v('2026-04-20T15:44:03.077+00:00', 'timestamp') == '2026-04-20T15:44:03.077+00:00'
    with pytest.raises(IndexBuildError):
        v('yes', 'bool')
    json.dumps([v('nan', 'float64')], allow_nan=False)      # what goes over the wire is strict JSON


def test_index_tables_of_the_golden_release():
    members = golden_members()
    data_model, tables = index_tables(members)
    record = json.loads(members['release.json'])
    assert data_model == record['data_model'] == 'spectroscopy/1'
    by_name = {t['name']: t for t in tables}
    # the data model's order, every table of the bundle, the rows the release declares
    assert [t['name'] for t in tables] == ['objects', 'spectra', 'line_fits', 'lines', 'catalog_matches', 'photometry',
                                          'photometry_bands', 'photometry_wide', 'photometry_pz', 'programs', 'observations',
                                          'pointings', 'shutters', 'files']
    assert by_name['programs']['key'] == ['program_slug'] and by_name['observations']['key'] == ['observation']
    assert {t['file'][len('tables/'):-len('.ecsv')]: t['rows'] for t in record['tables']} == {n: t['rows'] for n, t in by_name.items()}
    assert {t['file'][len('tables/'):-len('.ecsv')]: t['sha256'] for t in record['tables']} == {n: t['sha256'] for n, t in by_name.items()}
    assert by_name['objects']['key'] == ['object_id'] and by_name['lines']['key'] == ['spectrum_id', 'line']
    types = {c['name']: c['type'] for c in by_name['objects']['columns']}
    assert types['object_id'] == 'int64' and types['programs'] == 'list' and types['ra'] == 'float64'
    # the model's types, as the bundle states them: typed lists and timestamps (the ECSV says string)
    assert types['reviewed_spectrum_ids'] == 'list<int64>' and types['last_inspected_at'] == 'timestamp'
    assert {c['name']: c['type'] for c in by_name['photometry_pz']['columns']}['pz'] == 'list<float64>'
    # columns come from the file, not from today's declaration: the per-band columns of the wide table are there
    wide = {c['name']: c['type'] for c in by_name['photometry_wide']['columns']}
    assert len(wide) > 13 and wide['f444w_flux'] == 'float64'
    # what the schema's model_tables / model_columns say of each table, from the same document
    assert by_name['photometry_wide']['data_models'] == ['spectroscopy/1'] and by_name['photometry_wide']['surfaces'] == ['release']
    described = [c['name'] for c in by_name['photometry_wide']['model_columns']]
    assert described[-2:] == ['<band>_flux', '<band>_flux_err'] and 'f444w_flux' not in described
    assert by_name['objects']['surfaces'] == ['catalog', 'release']
    quality = next(c for c in by_name['objects']['model_columns'] if c['name'] == 'redshift_quality')
    assert quality['value_labels']['4'] and quality['bit_labels'] is None
    assert all(c['description'] for c in by_name['spectra']['columns'])
    obj = by_name['objects']['records'][0]
    assert isinstance(obj['object_id'], int) and isinstance(obj['programs'], list) and isinstance(obj['ra'], float)
    assert all(isinstance(i, int) for o in by_name['objects']['records'] for i in o['reviewed_spectrum_ids'] or [])
    assert all(len(r) == len(t['columns']) for t in tables for r in t['records'])
    json.dumps([t['records'] for t in tables], allow_nan=False)


def test_index_tables_refuses_a_bundle_it_cannot_describe():
    members = golden_members()
    with pytest.raises(IndexBuildError, match='data-model.json'):
        index_tables({k: v for k, v in members.items() if k != 'docs/data-model.json'})
    with pytest.raises(IndexBuildError, match='does not describe: extra'):
        index_tables({**members, 'tables/extra.ecsv': members['tables/files.ecsv']})
    with pytest.raises(IndexBuildError, match='no tables'):
        index_tables({k: v for k, v in members.items() if not k.startswith('tables/')})


def test_read_bundle_strips_the_top_directory():
    raw = io.BytesIO()
    with tarfile.open(fileobj=raw, mode='w:gz') as tar:
        for name, body in (('campfire-t/release.json', b'{}'), ('campfire-t/tables/a.ecsv', b'x')):
            info = tarfile.TarInfo(name)
            info.size = len(body)
            tar.addfile(info, io.BytesIO(body))
    assert dr_index.read_bundle(raw.getvalue()) == {'release.json': b'{}', 'tables/a.ecsv': b'x'}


class FakeClient:
    """Records the RPCs; answers the registry row and the release row it is given."""

    def __init__(self, registry=None, release=None):
        self.calls, self.registry, self.release = [], registry, release

    def rpc(self, name, params):
        self.calls.append((name, params))
        data = {'dr_index_begin': 'rel_t', 'dr_index_load': len(params.get('p_rows', [])),
                'dr_index_drop': ['rel_t'], 'dr_index_seal': {'tag': 't', 'schema': 'rel_t', 'rows': {}}}[name]
        return type('R', (), {'execute': lambda self: type('D', (), {'data': data})()})()

    def table(self, name):
        rows = {'dr_index_schemas': [self.registry] if self.registry else [], 'dr_releases': [self.release] if self.release else []}[name]
        q = type('Q', (), {})()
        for m in ('select', 'eq', 'limit'):
            setattr(q, m, lambda *a, _q=q, **k: _q)
        q.execute = lambda: type('D', (), {'data': rows})()
        return q


def test_load_index_begins_loads_in_batches_and_seals():
    data_model, tables = index_tables(golden_members())
    client = FakeClient()
    load_index(client, 't', data_model, tables, batch_rows=16, source={'bundle_sha256': 'sha256:x'})
    names = [c[0] for c in client.calls]
    assert names[0] == 'dr_index_begin' and names[-1] == 'dr_index_seal' and set(names[1:-1]) == {'dr_index_load'}
    begin = client.calls[0][1]
    assert begin['p_data_model'] == 'spectroscopy/1' and begin['p_source'] == {'bundle_sha256': 'sha256:x'}
    assert all('records' not in t for t in begin['p_tables'])       # the declaration, not the rows
    loaded = {}
    for _, p in client.calls[1:-1]:
        assert len(p['p_rows']) <= 16
        loaded[p['p_table']] = loaded.get(p['p_table'], 0) + len(p['p_rows'])
    assert loaded == {t['name']: t['rows'] for t in tables}
    client = FakeClient()
    load_index(client, 't', data_model, tables, rebuild=True)
    assert [c[0] for c in client.calls][:2] == ['dr_index_drop', 'dr_index_begin']


def _bundle(members):
    raw = io.BytesIO()
    with tarfile.open(fileobj=raw, mode='w:gz') as tar:
        for name in sorted(members):
            info = tarfile.TarInfo(f'campfire-t/{name}')
            info.size = len(members[name])
            tar.addfile(info, io.BytesIO(members[name]))
    return raw.getvalue()


class FakeS3:
    def __init__(self, objects):
        self.objects = objects

    def get_object(self, Bucket, Key):
        return {'Body': io.BytesIO(self.objects[Key])}


def test_build_index_reuses_an_index_sealed_from_the_same_tables():
    import hashlib
    members = golden_members()
    data = _bundle(members)
    release = {'tag': 't', 'scope': 'nirspec', 'state': 'published',
               'bundle': {'storage_key': 'dr/t/bundle/x/b.tar.gz', 'sha256': 'sha256:' + hashlib.sha256(data).hexdigest()}}
    s3 = FakeS3({'dr/t/bundle/x/b.tar.gz': data})
    data_model, tables = index_tables(members)
    registry = {'schema_name': 'rel_t', 'state': 'sealed', 'data_model': data_model,
                'tables': [{'name': t['name'], 'sha256': t['sha256']} for t in tables]}
    client = FakeClient(registry, release)
    out = dr_index.build_index(client, s3, 'data', 't')
    assert out['current'] and out['schema'] == 'rel_t' and client.calls == []
    # sealed from other tables: dropped and loaded again
    registry['tables'][0]['sha256'] = 'sha256:other'
    client = FakeClient(registry, release)
    dr_index.build_index(client, s3, 'data', 't')
    assert [c[0] for c in client.calls][:2] == ['dr_index_drop', 'dr_index_begin']
    # no index yet: built; a bundle that is not the recorded one, an imaging release, no bundle: refused
    client = FakeClient(None, release)
    dr_index.build_index(client, s3, 'data', 't')
    assert client.calls[0][0] == 'dr_index_begin'
    with pytest.raises(IndexBuildError, match='does not match'):
        dr_index.build_index(FakeClient(None, {**release, 'bundle': {**release['bundle'], 'sha256': 'sha256:no'}}), s3, 'data', 't')
    with pytest.raises(IndexBuildError, match='imaging release'):
        dr_index.build_index(FakeClient(None, {**release, 'scope': 'imaging'}), s3, 'data', 't')
    with pytest.raises(IndexBuildError, match='no bundle'):
        dr_index.build_index(FakeClient(None, {**release, 'bundle': None}), s3, 'data', 't')


# ---------------------------------------------------------------------------
# Against a local database: the golden release loads, reads as the public
# reader, and rebuilds to the same rows after its schema is dropped.
# ---------------------------------------------------------------------------
TAG = 'golden-ix-v0.1'
SCHEMA = 'rel_golden_ix_v0_1'
CLAIMS = """SELECT set_config('request.jwt.claims', '{"role":"service_role"}', false);\n"""


class PsqlClient:
    """`client.rpc(name, params).execute().data` over psql, as service role."""

    def rpc(self, name, params):
        def literal(v):
            if isinstance(v, bool) or not isinstance(v, (str, int)):
                return f"$cfq${json.dumps(v)}$cfq$::jsonb"
            return f"$cfq${v}$cfq$::text" if isinstance(v, str) else str(int(v))
        args = ', '.join(f"{k} => {literal(v)}" for k, v in params.items())
        sql = "\\set QUIET on\n" + CLAIMS + f"\\pset tuples_only on\n\\pset format unaligned\nSELECT 'OUT:' || to_json({name}({args}))::text;\n"

        def execute():
            r = run_sql(sql)
            assert r.returncode == 0, r.stderr
            out = [line[4:] for line in r.stdout.splitlines() if line.startswith('OUT:')]
            return type('D', (), {'data': json.loads(out[-1])})()
        return type('R', (), {'execute': staticmethod(execute)})()


def _query(sql):
    r = run_sql("\\set QUIET on\n\\pset tuples_only on\n\\pset format unaligned\n" + sql)
    assert r.returncode == 0, r.stderr
    return r.stdout.strip()


def _cleanup():
    run_sql(CLAIMS + f"SELECT dr_index_drop_internal('{TAG}');\nDELETE FROM dr_releases WHERE tag = '{TAG}';\n")


def _content():
    """A hash of every table's rows (the schema's model_tables and model_columns too), in key order."""
    names = _query(f"SELECT string_agg(tablename, ',' ORDER BY tablename) FROM pg_tables WHERE schemaname = '{SCHEMA}';").split(',')
    return {n: _query(f"SELECT md5(coalesce(string_agg(t::text, E'\\n' ORDER BY t::text), '')) || ' ' || count(*) FROM {SCHEMA}.{n} t;")
            for n in names}


@requires_local_db
def test_the_golden_release_loads_reads_and_rebuilds():
    data_model, tables = index_tables(golden_members())
    _cleanup()
    try:
        r = run_sql(f"""INSERT INTO dr_releases (tag, state, scope, components, version_label, published_at, bundle)
                        VALUES ('{TAG}', 'published', 'nirspec', '["nirspec"]', 'v0.1', now(), '{{"storage_key": "dr/{TAG}/bundle/x/b.tar.gz"}}');""")
        assert r.returncode == 0, r.stderr
        sealed = load_index(PsqlClient(), TAG, data_model, tables, batch_rows=7)
        assert sealed['schema'] == SCHEMA and sealed['rows'] == {t['name']: t['rows'] for t in tables}
        first = _content()
        model = {n: first.pop(n) for n in ('model_tables', 'model_columns')}
        assert {n: int(v.split()[1]) for n, v in first.items()} == {t['name']: t['rows'] for t in tables}
        first.update(model)
        # the schema describes its tables as the catalog does: the same columns as catalog.model_*
        for view in ('model_tables', 'model_columns'):
            want = _query(f"SELECT string_agg(column_name || ' ' || data_type, ',' ORDER BY ordinal_position) "
                          f"FROM information_schema.columns WHERE table_schema = 'catalog' AND table_name = '{view}';")
            got = _query(f"SELECT string_agg(column_name || ' ' || data_type, ',' ORDER BY ordinal_position) "
                         f"FROM information_schema.columns WHERE table_schema = '{SCHEMA}' AND table_name = '{view}';")
            assert got == want and got
        assert _query(f"SELECT string_agg(table_name, ',' ORDER BY position) FROM {SCHEMA}.model_tables;") == \
            ','.join(t['name'] for t in tables)
        assert _query(f"SELECT string_agg(column_name, ',' ORDER BY position) FROM {SCHEMA}.model_columns "
                      f"WHERE table_name = 'photometry_wide' AND column_name LIKE '<band>%';") == '<band>_flux,<band>_flux_err'
        assert _query(f"SELECT string_agg(column_name, ',' ORDER BY position) FROM {SCHEMA}.model_columns "
                      f"WHERE table_name = 'lines' AND is_key;") == 'spectrum_id,line'
        # the model's release SQL types: timestamps and typed lists
        types = _query(f"SELECT string_agg(table_name || '.' || column_name || ' ' || data_type || ' ' || udt_name, ',' ORDER BY table_name, column_name) "
                       f"FROM information_schema.columns WHERE table_schema = '{SCHEMA}' AND (table_name, column_name) IN "
                       f"(('objects', 'last_inspected_at'), ('objects', 'reviewed_spectrum_ids'), ('photometry_pz', 'pz'), "
                       f"('objects', 'programs'));")
        assert types == ('objects.last_inspected_at timestamp with time zone timestamptz,objects.programs ARRAY _text,'
                         'objects.reviewed_spectrum_ids ARRAY _int8,photometry_pz.pz ARRAY _float8')
        # the public SQL reader finds the schema in the registry and joins its tables
        as_reader = "BEGIN; SET LOCAL ROLE campfire_reader;\n"
        assert _query(as_reader + f"SELECT schema_name || ' ' || data_model FROM public.releases WHERE tag = '{TAG}'; ROLLBACK;") \
            .splitlines()[-1] == f'{SCHEMA} spectroscopy/1'
        joined = _query(as_reader + f"""SELECT count(*) FROM {SCHEMA}.spectra s JOIN {SCHEMA}.objects o USING (object_id)
                                        JOIN {SCHEMA}.files f ON f.spectrum_name = s.spectrum_name; ROLLBACK;""").splitlines()[-1]
        assert int(joined) > 0
        lists = _query(f"SELECT pg_typeof(programs)::text || ' ' || (cardinality(programs) > 0)::text FROM {SCHEMA}.objects LIMIT 1;")
        assert lists == 'text[] true'
        refused = run_sql(f"DELETE FROM {SCHEMA}.objects;")
        assert refused.returncode != 0 and 'sealed data release' in refused.stderr
        # the description of the tables is sealed with them, owned and granted as they are
        refused = run_sql(f"DELETE FROM {SCHEMA}.model_columns;")
        assert refused.returncode != 0 and 'sealed data release' in refused.stderr
        assert _query(f"SELECT string_agg(DISTINCT tableowner, ',') FROM pg_tables WHERE schemaname = '{SCHEMA}';") == \
            'campfire_release_owner'
        assert _query(as_reader + f"SELECT count(*) FROM {SCHEMA}.model_tables; ROLLBACK;").splitlines()[-1] == str(len(tables))
        # the recovery promise: drop the schema, rebuild it from the files, same rows
        load_index(PsqlClient(), TAG, data_model, tables, rebuild=True)
        assert _content() == first
    finally:
        _cleanup()
        assert _query(f"SELECT count(*) FROM pg_namespace WHERE nspname = '{SCHEMA}';") == '0'
