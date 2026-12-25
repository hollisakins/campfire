#!/usr/bin/env python3
"""Generate the catalog contract from the data model file, model/model.json.

model/model.json is the one statement of every table of the live catalog and
of a data release: columns, types, units, descriptions, and for the live
catalog the SQL of each view. This script writes what follows from it:

- supabase/schemas/catalog.sql: schema ``catalog``, one owner-run
  security-barrier view per table of the catalog surface, their comments and
  grants, the self-description views (``catalog.model_tables``,
  ``catalog.model_columns``, ``catalog.model_version``) and
  ``public.catalog_model_version()``;
- python/campfire/model.json: the same model, as package data.

    python scripts/sync_model.py                # rewrite both files
    python scripts/sync_model.py --check        # exit 1 if either is out of date
    python scripts/sync_model.py --check --db postgresql://...
                                                # also compare catalog.model_* in that database with the file
    python scripts/sync_model.py --column-comments
                                                # print the migration for the views' column comments

pg-delta generates the migration of catalog.sql like any schema file, except
the comments on the views' columns, which it does not carry: a change to a
catalog column's description or unit also needs the hand-written migration
``--column-comments`` prints (check_catalog_contract.sql fails without it).

The views run as their owner (postgres) with explicit row predicates, so the
SQL endpoint's role (campfire_reader) reads them without any grant on the base
tables; ``security_barrier`` keeps a reader's own functions from seeing rows
before the predicates do. Plain python3, no dependencies (``--db`` needs psql).
"""
import argparse
import json
import subprocess
import sys
from collections import OrderedDict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MODEL = ROOT / 'model' / 'model.json'
CATALOG_SQL = ROOT / 'supabase' / 'schemas' / 'catalog.sql'
PY_MIRROR = ROOT / 'python' / 'campfire' / 'model.json'

DATA_READERS = ['campfire_reader', 'service_role']
MODEL_READERS = ['anon', 'authenticated', 'service_role', 'campfire_reader']


def load_model(path=MODEL):
    with open(path) as fh:
        return json.load(fh, object_pairs_hook=OrderedDict)


def lines_of(v):
    """A SQL fragment in the model is a string or a list of lines."""
    return v if isinstance(v, list) else [v]


def validate(model):
    """Fail on a model the generator cannot turn into a consistent contract."""
    errors = []
    types = model['types']
    in_models = {}
    for mname, m in model['models'].items():
        for t in m['tables']:
            in_models.setdefault(t, []).append(f"{mname}/{m['version']}")
    for tname, t in model['tables'].items():
        names = [c['name'] for c in t['columns']]
        if len(set(names)) != len(names):
            errors.append(f'{tname}: repeated column name')
        if sorted(t['models']) != sorted(in_models.get(tname, [])):
            errors.append(f"{tname}: models {t['models']} disagree with the model lists {in_models.get(tname, [])}")
        for k in t['key']:
            if k not in names:
                errors.append(f'{tname}: key column {k} is not a column')
        if ('catalog' in t['surfaces']) != ('catalog' in t):
            errors.append(f'{tname}: a catalog spec belongs to a table on the catalog surface, and only there')
        for c in t['columns']:
            if c['type'] not in types:
                errors.append(f"{tname}.{c['name']}: unknown type {c['type']}")
            if not c.get('description'):
                errors.append(f"{tname}.{c['name']}: no description")
            surfaces = c.get('surfaces', t['surfaces'])
            if 'catalog' in surfaces and 'sql' not in c:
                errors.append(f"{tname}.{c['name']}: on the catalog surface without sql")
    for t in in_models:
        if t not in model['tables']:
            errors.append(f'model list names an unknown table {t}')
    if errors:
        sys.exit('model/model.json: ' + '; '.join(errors))


def table_rows(model):
    """The rows of catalog.model_tables, in model order."""
    rows = []
    for pos, (tname, t) in enumerate(model['tables'].items(), start=1):
        rows.append(OrderedDict([('table_name', tname), ('data_models', t['models']), ('position', pos),
                                 ('description', t['description']), ('key', t['key']), ('surfaces', t['surfaces'])]))
    return rows


def column_rows(model):
    """The rows of catalog.model_columns: every column, then a wide table's template columns ('<band>_<field>')."""
    rows = []
    for tname, t in model['tables'].items():
        cols = list(t['columns'])
        for f in t.get('release', {}).get('wide', {}).get('fields', []):
            cols.append(OrderedDict([('name', f"<band>_{f['name']}"),
                                     ('type', f['type']), ('unit', f['unit']), ('description', f['description'])]))
        for pos, c in enumerate(cols, start=1):
            rows.append(OrderedDict([
                ('table_name', tname), ('column_name', c['name']), ('position', pos), ('type', c['type']),
                ('unit', c['unit']), ('description', c['description']), ('is_key', c['name'] in t['key']),
                ('surfaces', c.get('surfaces', t['surfaces'])),
                ('value_labels', c.get('values')), ('bit_labels', c.get('bits'))]))
    return rows


# ---------------------------------------------------------------- SQL text

def lit(v):
    if v is None:
        return 'NULL'
    if isinstance(v, bool):
        return 'true' if v else 'false'
    if isinstance(v, int):
        return str(v)
    return "'" + str(v).replace("'", "''") + "'"


def arr(vs):
    # an empty list (a catalog table no data model holds) needs its type
    return 'ARRAY[' + ', '.join(lit(v) for v in vs) + ']' if vs else 'ARRAY[]::text[]'


def jsonb(v):
    return 'NULL' if v is None else lit(json.dumps(v, ensure_ascii=False))


def ident(name):
    return '"' + name.replace('"', '""') + '"'


def comment_text(description, unit):
    """The comment of a column: its description and, with a unit, ' [unit]' (as dr_index_begin writes it)."""
    return description + (f' [{unit}]' if unit else '')


def view_sql(tname, t):
    spec = t['catalog']
    cols = [c for c in t['columns'] if 'catalog' in c.get('surfaces', t['surfaces'])]
    head = 'SELECT '
    if spec.get('distinct_on'):
        head += 'DISTINCT ON (' + ', '.join(spec['distinct_on']) + ')\n       '
    select = (',\n       ').join(c['sql'] if c['sql'].endswith('.' + c['name']) else f"{c['sql']} AS {c['name']}"
                                  for c in cols)
    out = [f'CREATE OR REPLACE VIEW "catalog".{ident(tname)} WITH (security_barrier = true) AS',
           head + select]
    frm = lines_of(spec['from'])
    out.append('FROM ' + frm[0])
    out.extend(frm[1:])
    if spec.get('where'):
        w = lines_of(spec['where'])
        out.append('WHERE ' + w[0])
        out.extend('  ' + x for x in w[1:])
    if spec.get('group_by'):
        out.append('GROUP BY ' + ', '.join(spec['group_by']))
    if spec.get('order_by'):
        out.append('ORDER BY ' + ', '.join(spec['order_by']))
    out[-1] += ';'
    out.append(f'ALTER VIEW "catalog".{ident(tname)} OWNER TO "postgres";')
    out.append(f'COMMENT ON VIEW "catalog".{ident(tname)} IS {lit(t["description"])};')
    for c in cols:
        out.append(f'COMMENT ON COLUMN "catalog".{ident(tname)}.{ident(c["name"])} IS '
                   f'{lit(comment_text(c["description"], c["unit"]))};')
    out.append(f'REVOKE ALL ON TABLE "catalog".{ident(tname)} FROM PUBLIC, "anon", "authenticated";')
    out.append(f'GRANT SELECT ON TABLE "catalog".{ident(tname)} TO ' + ', '.join(ident(r) for r in DATA_READERS) + ';')
    return '\n'.join(out)


def values_view(name, columns, casts, rows, description):
    """A constant view over VALUES, the first row cast to the column types. Written as a
    SELECT from an aliased VALUES list, the form Postgres prints back, so pg-delta finds
    no difference between the schema file and the migration chain."""
    out = [f'CREATE OR REPLACE VIEW "catalog".{ident(name)} AS',
           'SELECT ' + ', '.join(f'v.{c}' for c in columns)]
    body = []
    for i, r in enumerate(rows):
        vals = []
        for v, cast in zip(r, casts):
            vals.append(f'{v}::{cast}' if i == 0 and cast else v)
        body.append('(' + ', '.join(vals) + ')')
    out.append('FROM (VALUES ' + ',\n             '.join(body) + ') AS v(' + ', '.join(columns) + ');')
    out.append(f'ALTER VIEW "catalog".{ident(name)} OWNER TO "postgres";')
    out.append(f'COMMENT ON VIEW "catalog".{ident(name)} IS {lit(description)};')
    out.append(f'REVOKE ALL ON TABLE "catalog".{ident(name)} FROM PUBLIC, "anon", "authenticated";')
    out.append(f'GRANT SELECT ON TABLE "catalog".{ident(name)} TO ' + ', '.join(ident(r) for r in MODEL_READERS) + ';')
    return '\n'.join(out)


def catalog_sql(model):
    major, minor = model['catalog_version']['major'], model['catalog_version']['minor']
    parts = [
        '-- GENERATED by scripts/sync_model.py from model/model.json: edit the model file and regenerate.',
        '--',
        '-- Schema catalog: the live catalog under the data model\'s names, one view per',
        '-- table of the model\'s catalog surface: what POST /api/v1/sql reads',
        '-- (web/lib/server/sql.ts). A view holds the rows of the programs its',
        '-- connection was opened for (sql_reader_programs(), functions.sql), and none',
        '-- on any other connection. Each runs as its owner (postgres) with that rule',
        '-- written out, so campfire_reader reads it with no grant on the base tables;',
        '-- security_barrier keeps functions in the caller\'s SQL from seeing rows before',
        '-- the rule does. The portal reads the base tables under RLS and never these',
        '-- views. The model_* views describe',
        '-- the model itself. pg-delta does not migrate the COMMENT ON COLUMN lines:',
        '-- scripts/sync_model.py --column-comments prints the migration that does.',
        '-- Guards: check_catalog_contract.sql, check_reader_role.sql.',
        '',
        'CREATE SCHEMA IF NOT EXISTS "catalog";',
        'ALTER SCHEMA "catalog" OWNER TO "postgres";',
        'COMMENT ON SCHEMA "catalog" IS ' + lit('The live CAMPFIRE catalog under the data model\'s names: '
                                               'one view per table (catalog.model_tables), the rows the caller of the SQL endpoint may read.') + ';',
        'REVOKE ALL ON SCHEMA "catalog" FROM PUBLIC;',
        'GRANT USAGE ON SCHEMA "catalog" TO ' + ', '.join(ident(r) for r in MODEL_READERS) + ';',
    ]
    for tname, t in model['tables'].items():
        if 'catalog' in t['surfaces']:
            parts += ['', view_sql(tname, t)]

    trows = [[lit(r['table_name']), arr(r['data_models']), lit(r['position']), lit(r['description']),
              arr(r['key']), arr(r['surfaces'])] for r in table_rows(model)]
    parts += ['', values_view(
        'model_tables', ['table_name', 'data_models', 'position', 'description', 'key', 'surfaces'],
        ['text', 'text[]', 'integer', 'text', 'text[]', 'text[]'], trows,
        'The tables of the data model, in model order: the data models that hold each, its description, its key '
        'and its surfaces (catalog: a view of this schema; release: a table of a data release).')]
    crows = [[lit(r['table_name']), lit(r['column_name']), lit(r['position']), lit(r['type']), lit(r['unit']),
              lit(r['description']), lit(r['is_key']), arr(r['surfaces']), jsonb(r['value_labels']),
              jsonb(r['bit_labels'])] for r in column_rows(model)]
    parts += ['', values_view(
        'model_columns', ['table_name', 'column_name', 'position', 'type', 'unit', 'description', 'is_key',
                          'surfaces', 'value_labels', 'bit_labels'],
        ['text', 'text', 'integer', 'text', 'text', 'text', 'boolean', 'text[]', 'jsonb', 'jsonb'], crows,
        'The columns of the data model\'s tables, in table order: type, unit, description, whether the column is '
        'part of the key, its surfaces, and the labels of an enumeration or a bitmask. A wide table\'s per-band '
        'columns are one template row each (<band>_<field>).')]
    parts += ['', values_view('model_version', ['major', 'minor'], ['integer', 'integer'],
                              [[lit(major), lit(minor)]],
                              'Version of the live catalog\'s tables as (major, minor): the same as '
                              'public.catalog_model_version().')]
    parts += ['', '\n'.join([
        '-- catalog_model_version: the version of the live catalog\'s tables. A client',
        '-- compares the major with the one it was written for (GET /api/v1/version',
        '-- reports it, and begin_deploy_scope checks a writer\'s): a rename, a removal',
        '-- or a change of what a column or key means is a new major; an added column',
        '-- or table is a minor, which an older client ignores.',
        'CREATE OR REPLACE FUNCTION public.catalog_model_version()',
        'RETURNS TABLE (major integer, minor integer)',
        'LANGUAGE sql IMMUTABLE',
        'SET search_path = public, pg_temp',
        f'AS $$ SELECT {major}, {minor} $$;',
        '',
        'COMMENT ON FUNCTION public.catalog_model_version() IS ' + lit(
            'Version of the live catalog tables as (major, minor), from model/model.json (catalog.model_version '
            'reports the same). A new major is a breaking change (rename, removal, changed meaning); a minor adds '
            'columns or tables. Major 0 is the tables before the primary data model; major 1 the tables under its names.') + ';',
        '',
        'REVOKE ALL ON FUNCTION public.catalog_model_version() FROM PUBLIC, anon;',
        'GRANT EXECUTE ON FUNCTION public.catalog_model_version() TO authenticated, service_role;',
    ])]
    return '\n'.join(parts) + '\n'


def column_comments_sql(model):
    """The column comments of the catalog views, as a migration. pg-delta does not carry a
    comment on a view's column into the migrations it generates, so these reach a database
    only through a hand-written migration: print this whenever a description or a unit of a
    catalog column changes (check_catalog_contract.sql fails until it is applied)."""
    out = ["SET lock_timeout = '5s';", "SET statement_timeout = '60s';", '',
           '-- GENERATED by scripts/sync_model.py --column-comments from model/model.json:',
           '-- the comments of the catalog views\' columns, which pg-delta does not migrate.']
    for tname, t in model['tables'].items():
        if 'catalog' not in t['surfaces']:
            continue
        for c in t['columns']:
            if 'catalog' in c.get('surfaces', t['surfaces']):
                out.append(f'COMMENT ON COLUMN "catalog".{ident(tname)}.{ident(c["name"])} IS '
                           f'{lit(comment_text(c["description"], c["unit"]))};')
    return '\n'.join(out) + '\n'


def mirror_json(model):
    out = OrderedDict([('_generated', 'GENERATED by scripts/sync_model.py from model/model.json; do not edit.')])
    out.update(model)
    return json.dumps(out, indent=1, ensure_ascii=False) + '\n'


# ---------------------------------------------------------------- database comparison

DB_QUERY = """SELECT jsonb_build_object(
  'tables', (SELECT jsonb_agg(to_jsonb(t) ORDER BY t.position) FROM catalog.model_tables t),
  'columns', (SELECT jsonb_agg(to_jsonb(c) ORDER BY c.table_name, c.position) FROM catalog.model_columns c),
  'version', (SELECT jsonb_agg(to_jsonb(v)) FROM catalog.model_version v))"""


def db_differences(model, got):
    """What the database's catalog.model_* views say that the file does not, as a list of messages."""
    diffs = []
    want_t = [dict(r) for r in table_rows(model)]
    if got['tables'] != want_t:
        diffs.append('catalog.model_tables differs from the file')
    want_c = sorted((dict(r) for r in column_rows(model)), key=lambda r: (r['table_name'], r['position']))
    got_c = sorted(got['columns'] or [], key=lambda r: (r['table_name'], r['position']))
    if len(got_c) != len(want_c):
        diffs.append(f'catalog.model_columns has {len(got_c)} rows, the file {len(want_c)}')
    for g, w in zip(got_c, want_c):
        if g != w:
            diffs.append(f"catalog.model_columns {w['table_name']}.{w['column_name']} differs from the file")
    v = model['catalog_version']
    if got['version'] != [{'major': v['major'], 'minor': v['minor']}]:
        diffs.append(f"catalog.model_version is {got['version']}, the file {v}")
    return diffs


def query_db(url):
    r = subprocess.run(['psql', url, '-X', '-q', '-t', '-A', '-v', 'ON_ERROR_STOP=1', '-c', DB_QUERY],
                       capture_output=True, text=True, timeout=60)
    if r.returncode != 0:
        sys.exit(f'psql failed: {r.stderr.strip()}')
    return json.loads(r.stdout)


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument('--check', action='store_true', help='exit 1 if a generated file is out of date')
    ap.add_argument('--db', help='with --check: also compare catalog.model_* in this database with the file')
    ap.add_argument('--column-comments', action='store_true',
                    help='print the migration that sets the catalog views\' column comments')
    args = ap.parse_args()

    model = load_model()
    validate(model)
    if args.column_comments:
        sys.stdout.write(column_comments_sql(model))
        return
    outputs = {CATALOG_SQL: catalog_sql(model), PY_MIRROR: mirror_json(model)}
    if args.check:
        stale = [p for p, text in outputs.items() if not p.exists() or p.read_text() != text]
        for p in stale:
            print(f'{p.relative_to(ROOT)} is out of date: run python scripts/sync_model.py', file=sys.stderr)
        diffs = db_differences(model, query_db(args.db)) if args.db else []
        for d in diffs:
            print(d, file=sys.stderr)
        sys.exit(1 if stale or diffs else 0)
    for p, text in outputs.items():
        p.write_text(text)
        print(f'wrote {p.relative_to(ROOT)}')


if __name__ == '__main__':
    main()
