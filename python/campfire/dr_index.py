"""The database index of a release, loaded from the release's own files.

A spectroscopy release is browsed and queried in SQL through one schema of
its own, ``rel_<tag>``: its tables as plain rows, with the columns of its day.
This module fills that schema from the release bundle (``dr_bundle.py``) and
from nothing else: the tables are the bundle's ``tables/*.ecsv``, the columns
are the ones each file's header declares, and the keys and list columns come
from the bundle's ``docs/data-model.json``, which also fills the schema's own
``model_tables`` and ``model_columns`` (the columns of ``catalog.model_tables``
and ``catalog.model_columns``: the data model of the release's day, readable
beside its tables). Nothing is read from live or
frozen rows, so the schema can be dropped and rebuilt from the files at any
time (``campfire dr index TAG --rebuild``), and a release loads the same
whatever today's data model looks like.

The database side is three functions (``supabase/schemas/functions.sql``):
``dr_index_begin`` creates the schema and its empty tables, ``dr_index_load``
inserts a batch of rows, ``dr_index_seal`` checks the counts, adds keys and
indexes, makes the tables read-only and grants them to the reading roles.

Types are the data model's as the bundle states them (``int64``, ``float64``,
``bool``, ``string``, ``timestamp``, ``list`` / ``list<string>``,
``list<int64>``, ``list<float64>``); a column the declaration does not list
(a band's column of a wide table) takes its ECSV datatype.

Values: a missing value is an empty field in the ECSV and NULL in the table;
a list column is the comma-separated string of the ECSV, split into an array
of its element type; a timestamp is its ISO 8601 text; a non-finite float
(``nan``, ``inf``) stays one.

An imaging release has no schema: it is a few hundred rows and its pages read
the release's files.
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import tarfile

KIND = 'release'
BATCH_ROWS = 2000
#: The column types a release's files may declare. Fixed here, not read from
#: today's model: an old release loads with the types of its day.
_SCALARS = {'int64', 'float64', 'bool', 'string', 'timestamp'}
_LISTS = {'list': 'string', 'list<string>': 'string', 'list<int64>': 'int64', 'list<float64>': 'float64'}


class IndexBuildError(ValueError):
    """The release cannot be indexed as asked (no bundle, a file that does not parse)."""


def parse_ecsv(text: str) -> tuple[list[dict], list[list[str]]]:
    """``(columns, rows)`` of an ECSV as this package writes it (``dr_ecsv.to_ecsv``):
    the header's column declarations (``name``, ``datatype``, ``unit``,
    ``description``) and each row's cells as text. Comma-delimited, a JSON
    object per column in the header; anything else is refused."""
    lines = text.split('\n')
    if not lines or lines[0].strip() != '# %ECSV 1.0':
        raise IndexBuildError("not an ECSV 1.0 file")
    columns, n_head, in_datatype = [], 0, False
    for n_head, line in enumerate(lines):
        if not line.startswith('#'):
            break
        body = line[1:].strip()
        if body.startswith('delimiter:') and body.split(':', 1)[1].strip().strip("'\"") != ',':
            raise IndexBuildError("the table is not comma-delimited")
        if body == 'datatype:':
            in_datatype = True
        elif in_datatype and body.startswith('- '):
            try:
                columns.append(json.loads(body[2:]))
            except ValueError as e:
                raise IndexBuildError(f"unreadable column declaration: {body[:80]}") from e
        elif in_datatype:
            in_datatype = False
    rows = list(csv.reader(io.StringIO('\n'.join(lines[n_head:])), strict=True))
    rows = [r for r in rows if r]
    if not columns or not rows or rows[0] != [c['name'] for c in columns]:
        raise IndexBuildError("the column names do not match the header's declarations")
    width = len(columns)
    for r in rows[1:]:
        if len(r) != width:
            raise IndexBuildError(f"a row has {len(r)} fields, the table {width} columns")
    return columns, rows[1:]


def _value(cell: str, kind: str):
    """One ECSV cell as the JSON value ``dr_index_load`` takes."""
    if cell == '':
        return None
    if kind in _LISTS:
        return [_scalar(x, _LISTS[kind]) for x in cell.split(',')]
    return _scalar(cell, kind)


def _scalar(cell: str, kind: str):
    if kind == 'int64':
        return int(cell)
    if kind == 'float64':
        low = cell.lower()
        if low in ('nan', 'inf', '-inf', '+inf'):       # JSON has no such number; Postgres reads the word
            return {'nan': 'NaN', 'inf': 'Infinity', '+inf': 'Infinity', '-inf': '-Infinity'}[low]
        return float(cell)
    if kind == 'bool':
        if cell not in ('True', 'False'):
            raise IndexBuildError(f"not a boolean: {cell!r}")
        return cell == 'True'
    return cell


def read_bundle(data: bytes) -> dict[str, bytes]:
    """The files of a bundle archive, keyed by their path inside ``campfire-<tag>/``."""
    out = {}
    with tarfile.open(fileobj=io.BytesIO(data), mode='r:gz') as tar:
        for m in tar:
            if m.isfile():
                out[m.name.split('/', 1)[1] if '/' in m.name else m.name] = tar.extractfile(m).read()
    return out


def index_tables(members: dict[str, bytes]) -> tuple[str, list[dict]]:
    """``(data_model, tables)`` of a bundle's files, as ``dr_index_begin``
    takes them, each table also carrying its ``records`` (rows as JSON
    objects). Tables come in the data model's order; a table the model lists
    whose file the bundle lacks is left out, a file the model does not list
    is refused. Each table also carries what the schema's ``model_tables`` and
    ``model_columns`` say of it (``data_models``, ``surfaces``,
    ``model_columns``), from the same document."""
    try:
        model = json.loads(members['docs/data-model.json'])
        record = json.loads(members['release.json'])
    except KeyError as e:
        raise IndexBuildError(f"the bundle has no {e.args[0]}") from e
    data_model = record.get('data_model') or f"{model['model']}/{model['version']}"
    files = {p[len('tables/'):-len('.ecsv')]: p for p in members if p.startswith('tables/') and p.endswith('.ecsv')}
    unknown = sorted(set(files) - set(model['tables']))
    if unknown:
        raise IndexBuildError(f"tables the data model does not describe: {', '.join(unknown)}")
    tables = []
    for name, decl in model['tables'].items():
        if name not in files:
            continue
        raw = members[files[name]]
        columns, rows = parse_ecsv(raw.decode('utf-8'))
        declared = {c['name']: c.get('type') for c in decl.get('columns', [])}
        cols = []
        for c in columns:
            kind = declared.get(c['name']) or c.get('datatype')
            if kind not in _SCALARS and kind not in _LISTS:
                raise IndexBuildError(f"{name}.{c['name']}: unknown type {kind!r}")
            cols.append({'name': c['name'], 'type': kind, 'unit': c.get('unit'), 'description': c.get('description')})
        names, kinds = [c['name'] for c in cols], [c['type'] for c in cols]
        try:
            records = [{n: _value(cell, k) for n, k, cell in zip(names, kinds, row)} for row in rows]
        except ValueError as e:
            raise IndexBuildError(f"{name}: {e}") from e
        tables.append({'name': name, 'description': decl.get('description'), 'key': decl.get('key') or [],
                       'rows': len(records), 'sha256': 'sha256:' + hashlib.sha256(raw).hexdigest(),
                       'columns': cols, **_model_rows(decl, data_model), 'records': records})
    if not tables:
        raise IndexBuildError("the bundle has no tables")
    return data_model, tables


def _model_rows(decl: dict, data_model: str) -> dict:
    """What ``model_tables`` and ``model_columns`` of the schema say of a table:
    ``{data_models, surfaces, model_columns}``, from its declaration in the
    bundle's data-model document. A wide table's per-band columns are one
    template row each (``<band>_<field>``), as in ``catalog.model_columns``.
    A document of an older release that lacks a field gives the release's
    data model and the release surface."""
    surfaces = list(decl.get('surfaces') or ['release'])
    cols = [*(decl.get('columns') or []),
            *({**f, 'name': f"<band>_{f['name']}"} for f in (decl.get('wide') or {}).get('fields') or [])]
    return {'data_models': list(decl.get('data_models') or [data_model]), 'surfaces': surfaces,
            'model_columns': [{'name': c['name'], 'type': c.get('type'), 'unit': c.get('unit'),
                               'description': c.get('description'), 'surfaces': list(c.get('surfaces') or surfaces),
                               'value_labels': c.get('values'), 'bit_labels': c.get('bits')} for c in cols]}


def fetch_bundle(client, s3, bucket: str, tag: str) -> tuple[dict, bytes]:
    """``(recorded bundle, its bytes)`` of *tag*, checked against the recorded hash."""
    rows = client.table('dr_releases').select('tag,scope,state,bundle').eq('tag', tag).limit(1).execute().data or []
    if not rows:
        raise IndexBuildError(f"no release {tag}")
    release = rows[0]
    if release.get('scope') != 'nirspec':
        raise IndexBuildError(f"{tag} is an imaging release; it has no index schema")
    bundle = release.get('bundle') or {}
    if not bundle.get('storage_key'):
        raise IndexBuildError(f"{tag} has no bundle (run `campfire dr bundle {tag}` first)")
    data = s3.get_object(Bucket=bucket, Key=bundle['storage_key'])['Body'].read()
    if 'sha256:' + hashlib.sha256(data).hexdigest() != bundle.get('sha256'):
        raise IndexBuildError(f"{bundle['storage_key']} does not match the hash the release records")
    return bundle, data


def load_index(client, tag: str, data_model: str, tables: list[dict], *, source: dict | None = None,
               rebuild: bool = False, batch_rows: int = BATCH_ROWS, log=None) -> dict:
    """Create, fill and seal the index schema of *tag* from *tables*
    (``index_tables``). With ``rebuild`` a sealed index is dropped first.
    Returns what ``dr_index_seal`` does: ``{tag, schema, data_model, rows}``."""
    say = log or (lambda m: None)
    if rebuild:
        client.rpc('dr_index_drop', {'p_tag': tag, 'p_kind': KIND}).execute()
    declared = [{k: v for k, v in t.items() if k != 'records'} for t in tables]
    schema = client.rpc('dr_index_begin', {'p_tag': tag, 'p_kind': KIND, 'p_data_model': data_model,
                                           'p_tables': declared, 'p_source': source or {}}).execute().data
    for t in tables:
        records = t['records']
        for i in range(0, len(records), batch_rows):
            client.rpc('dr_index_load', {'p_tag': tag, 'p_kind': KIND, 'p_table': t['name'],
                                         'p_rows': records[i:i + batch_rows]}).execute()
        say(f"  {schema}.{t['name']}: {len(records):,} rows")
    return client.rpc('dr_index_seal', {'p_tag': tag, 'p_kind': KIND}).execute().data


def build_index(client, s3, bucket: str, tag: str, *, rebuild: bool = False, log=None) -> dict:
    """Build the index schema of *tag* from its recorded bundle. An index
    already sealed from the same tables is left alone (``current: True``)
    unless ``rebuild``: the bundle is rebuilt whenever the page or the docs
    change, its tables are not."""
    bundle, data = fetch_bundle(client, s3, bucket, tag)
    data_model, tables = index_tables(read_bundle(data))
    have = index_status(client, tag)
    if have and have.get('state') == 'sealed' and not rebuild:
        same = (have.get('data_model') == data_model
                and [(t['name'], t.get('sha256')) for t in have.get('tables') or []]
                == [(t['name'], t['sha256']) for t in tables])
        if same:
            return {'tag': tag, 'schema': have['schema_name'], 'data_model': data_model, 'current': True,
                    'rows': {t['name']: t['rows'] for t in tables}}
        rebuild = True      # sealed from other tables: the release's files are the truth
    return load_index(client, tag, data_model, tables, rebuild=rebuild, log=log,
                      source={'bundle_key': bundle['storage_key'], 'bundle_sha256': bundle.get('sha256')})


def drop_index(client, tag: str) -> list[str]:
    """Drop the index schema of *tag*; the names of the schemas dropped."""
    return client.rpc('dr_index_drop', {'p_tag': tag, 'p_kind': KIND}).execute().data or []


def index_status(client, tag: str) -> dict | None:
    """The registry row of *tag*'s index (``dr_index_schemas``), or None."""
    rows = (client.table('dr_index_schemas').select('tag,kind,schema_name,data_model,state,tables,source,sealed_at')
            .eq('tag', tag).eq('kind', KIND).limit(1).execute().data) or []
    return rows[0] if rows else None

