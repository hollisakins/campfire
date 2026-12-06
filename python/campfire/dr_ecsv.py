"""A release's tables as ECSV: what a reader downloads.

The export files of a release are JSON Lines (``python/dr-format-v1.md``):
the format the client and the API merge on, with nested columns. A reader
gets each table as ECSV instead, which astropy reads with units and types
(``Table.read(path)``) and which is plain text for everything else. The
columns of each table are declared once, in ``dr_tables.json``, the release's
data model (type, unit and description of every column; ``data_model_markdown``
writes the document a release carries):

* a list column becomes a comma-separated string;
* line fits are two tables: ``line_fits``, one row per fit, and ``lines``,
  one row per fit and emission line (a long table: its columns do not depend
  on which lines the release happens to hold);
* photometry gets one set of columns per band (``<band>_flux``,
  ``<band>_flux_err``), empty where a row lacks the band;
* a column the declaration does not know is kept, after the declared ones.

This is the only writer: the tables are built once with the release and the
release page redirects to them. ``tests/data/dr_ecsv_fixture.json`` pins the
text. Numbers are written with shortest round-trip digits and no ``.0``
(``format_number``), independent of the language's float repr.
"""
from __future__ import annotations

import json
from decimal import Decimal
from functools import lru_cache
from pathlib import Path

SCHEMA_PATH = Path(__file__).with_name('dr_tables.json')


@lru_cache(maxsize=1)
def schema() -> dict:
    return {k: v for k, v in json.loads(SCHEMA_PATH.read_text(encoding='utf-8')).items() if not k.startswith('_')}


def table_name(stream: str) -> str:
    """The name a table goes by in file names (the manifest is ``files``)."""
    return (schema().get(stream) or {}).get('name') or stream


def derived_tables(stream: str, model: str | None = None) -> list[str]:
    """The tables built from *stream*'s rows besides its own (``lines`` from
    ``line_fits``, ``mosaics`` from the file list), those of *model* when given."""
    keep = None if model is None else json.loads(SCHEMA_PATH.read_text(encoding='utf-8'))['_models'][model]['tables']
    return [k for k, v in schema().items() if isinstance(v, dict) and v.get('from') == stream
            and (keep is None or k in keep)]


def _explode(spec: dict, rows: list[dict]) -> list[dict]:
    """One row per entry of the nested object at ``explode.path``: the entry's
    fields, its key, and the parent row's ``carry`` columns. Entries in order
    of ``order_by`` (missing last), then key."""
    ex = spec['explode']
    out = []
    for r in rows:
        entries = _dig(r, ex['path']) or {}
        def at(k):
            v = entries[k].get(ex['order_by']) if ex.get('order_by') and isinstance(entries[k], dict) else None
            return (v is None, v or 0, k)
        for k in sorted(entries, key=at):
            entry = entries[k] if isinstance(entries[k], dict) else {}
            out.append({**entry, **{c: r.get(c) for c in ex.get('carry') or []}, ex['key']: k})
    return out


def _group(spec: dict, rows: list[dict]) -> list[dict]:
    """One row per distinct ``group.by`` values: the ``by`` columns, the
    ``first`` columns as the group's first row has them, ``<spread value>_<field>``
    for each row of the group, and the ``sum`` columns added up. Sorted by the
    ``by`` values (missing first).

    With ``group.over``, a row stands for each entry of its list at that
    column (the entry's fields over the row's), and a row without one is left
    out: a mosaic's file names every mosaic it is, since an epoch that is the
    full mosaic under another name is a second mosaic on the same file.
    Without it, the rows are those matching ``group.where``."""
    g = spec['group']
    out: dict[tuple, dict] = {}
    for parent in rows:
        if g.get('over'):
            members = [{**parent, **e} for e in parent.get(g['over']) or [] if isinstance(e, dict)]
        else:
            members = [] if any(parent.get(k) != v for k, v in (g.get('where') or {}).items()) else [parent]
        for r in members:
            key = tuple(r.get(c) if r.get(c) != '' else None for c in g['by'])      # '' is a missing value
            row = out.setdefault(key, {**dict(zip(g['by'], key)), **{c: r.get(c) for c in g.get('first') or []},
                                       **{c: 0 for c in g.get('sum') or []}})
            if r.get(g['spread']) is not None:
                for f in g['fields']:
                    row[f"{r[g['spread']]}_{f}"] = r.get(f)
            for c in g.get('sum') or []:
                row[c] += int(r.get(c) or 0)
    return [out[k] for k in sorted(out, key=lambda k: tuple((v is not None, v or '') for v in k))]


def format_number(x) -> str:
    """A number as JavaScript's ``String(x)`` writes it."""
    if isinstance(x, bool):
        return 'True' if x else 'False'
    if isinstance(x, int):
        x = float(x) if abs(x) >= 2 ** 53 else x
        if isinstance(x, int):
            return str(x)
    if x != x:
        return 'nan'
    if x in (float('inf'), float('-inf')):
        return 'inf' if x > 0 else '-inf'
    if x == 0:
        return '0'
    sign, digits, exp = Decimal(repr(float(x))).as_tuple()
    digits = list(digits)
    while len(digits) > 1 and digits[-1] == 0:      # 1.50e3 -> 15 x 10^2
        digits.pop()
        exp += 1
    d = ''.join(map(str, digits))
    n = len(d) + exp                                 # the decimal point sits after n digits
    if -6 < n <= 21:
        if n <= 0:
            body = '0.' + '0' * (-n) + d
        elif n >= len(d):
            body = d + '0' * (n - len(d))
        else:
            body = d[:n] + '.' + d[n:]
    else:
        e = n - 1
        body = d[0] + ('.' + d[1:] if len(d) > 1 else '') + 'e' + ('+' if e >= 0 else '-') + str(abs(e))
    return ('-' if sign else '') + body


def _text(v) -> str:
    if isinstance(v, str):
        return v
    if isinstance(v, (bool, int, float)):
        return format_number(v)
    return json.dumps(v, separators=(',', ':'), ensure_ascii=False)


def _quote(s: str) -> str:
    if s == '' or s != s.strip() or s.startswith('#') or any(c in s for c in '",\n\r'):
        return '"' + s.replace('"', '""') + '"'
    return s


def _cell(v, datatype: str) -> str:
    """One value as ECSV text; a missing value is an empty field."""
    if v is None:
        return ''
    if datatype == 'list':
        return _quote(','.join(_text(x) for x in v) if isinstance(v, list) else _text(v))
    if datatype == 'string':
        return _quote(_text(v))
    if datatype == 'bool':
        return 'True' if v else 'False'
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return format_number(v)
    return _quote(_text(v))


def _dig(row: dict, path: list[str]):
    v = row
    for k in path:
        v = v.get(k) if isinstance(v, dict) else None
    return v


def _infer(values: list) -> str:
    kinds = {('bool' if isinstance(v, bool) else 'float64' if isinstance(v, (int, float)) else
              'list' if isinstance(v, list) else 'string') for v in values if v is not None}
    return kinds.pop() if len(kinds) == 1 else 'string'


def _columns(spec: dict) -> list[dict]:
    """The declared columns of a table: ``{name, datatype, unit, description, get}``
    (``get``: the path the value is read at in an export row)."""
    out = []
    for c in spec.get('columns') or []:
        out.append({'name': c['name'], 'datatype': c['type'], 'unit': c.get('unit'),
                    'description': c.get('description'), 'get': [c.get('from') or c['name']]})
    for c in spec.get('extract') or []:
        out.append({'name': c['name'], 'datatype': c['type'], 'unit': c.get('unit'),
                    'description': c.get('description'), 'get': list(c['from'])})
    return out


def table_values(stream: str, rows: list[dict]) -> tuple[list[dict], list[list]]:
    """``(columns, values)``: the columns of *stream*'s table for these rows
    (``[{name, datatype, unit, description}]``) and each row's values as they
    are in the export (``None`` where missing). Every format is written from this."""
    spec = schema().get(stream) or {'columns': []}
    if spec.get('explode'):
        rows = _explode(spec, rows)
    if spec.get('group'):
        rows = _group(spec, rows)
    columns = _columns(spec)
    wide = spec.get('wide')
    known = {c['get'][0] for c in columns} | set(spec.get('drop') or []) | ({wide['path'][0]} if wide else set())
    extra = sorted({k for r in rows for k in r} - known)
    for name in extra:       # a column the declaration does not know is kept, undocumented
        columns.append({'name': name, 'datatype': _infer([r.get(name) for r in rows]), 'unit': None,
                        'description': None, 'get': [name]})
    if wide:
        order: dict[str, float] = {}
        for r in rows:
            for key, entry in (_dig(r, wide['path']) or {}).items():
                at = entry.get(wide['order_by']) if wide.get('order_by') and isinstance(entry, dict) else None
                if key not in order or (order[key] is None and at is not None):
                    order[key] = at
        for key in sorted(order, key=lambda k: (order[k] is None, order[k] or 0, k)):
            for f in wide['fields']:
                columns.append({'name': f"{key}_{f['name']}", 'datatype': f['type'], 'unit': f.get('unit'),
                                'description': f.get('description'), 'get': [*wide['path'], key, f['name']]})
    values = [[_dig(r, c['get']) for c in columns] for r in rows]
    return [{k: c[k] for k in ('name', 'datatype', 'unit', 'description')} for c in columns], values


def flatten(stream: str, rows: list[dict]) -> tuple[list[dict], list[list[str]]]:
    """``(columns, cells)``: the table's columns and each row's cells as ECSV text."""
    columns, values = table_values(stream, rows)
    return columns, [[_cell(v, c['datatype']) for v, c in zip(row, columns)] for row in values]


def list_text(v) -> str:
    """A list value as the comma-separated string every format writes."""
    return ','.join(_text(x) for x in v) if isinstance(v, list) else _text(v)


def _json(v) -> str:
    return json.dumps(v, separators=(',', ':'), ensure_ascii=False)


def data_model_of(stream: str) -> str | None:
    """``<model>/<version>`` of the first data model that lists *stream*'s table."""
    for name, m in (json.loads(SCHEMA_PATH.read_text(encoding='utf-8')).get('_models') or {}).items():
        if stream in m['tables']:
            return f"{name}/{m['version']}"
    return None


def to_ecsv(stream: str, rows: list[dict], meta: dict | None = None) -> str:
    """The ECSV text of *stream*'s table. *meta* goes in the header (the
    release and table it is). Each column carries its unit and description."""
    columns, cells = flatten(stream, rows)
    head = ['# %ECSV 1.0', '# ---', "# delimiter: ','", '# datatype:']
    for c in columns:
        entry = {'name': c['name']}
        if c['unit']:
            entry['unit'] = c['unit']
        entry['datatype'] = 'string' if c['datatype'] == 'list' else c['datatype']
        if c['description']:
            entry['description'] = c['description']
        head.append('# - ' + _json(entry))
    if meta:
        head.append('# meta: ' + _json(meta))
    head.append('# schema: astropy-2.0')
    head.append(','.join(_quote(c['name']) for c in columns))
    return '\n'.join(head + [','.join(r) for r in cells]) + '\n'


def undocumented() -> list[str]:
    """Declared columns without a description or without an explicit unit
    (``null`` for a dimensionless one): the build of a release fails on any."""
    bad = []
    for table, spec in schema().items():
        for c in [*(spec.get('columns') or []), *(spec.get('extract') or []), *((spec.get('wide') or {}).get('fields') or [])]:
            if not (c.get('description') or '').strip() or 'unit' not in c:
                bad.append(f"{table}.{c.get('name')}")
        if not (spec.get('description') or '').strip() or not spec.get('key'):
            bad.append(f"{table} (table description or key)")
    return bad


def data_model_markdown(model: str) -> str:
    """The data-model document of *model* (``spectroscopy``, ``imaging-field``):
    every table and column with its type, unit and description. A release
    carries it (``docs/data-model.md`` of the bundle)."""
    models = json.loads(SCHEMA_PATH.read_text(encoding='utf-8'))['_models']
    m = models[model]
    tables = [k for k in schema() if k in m['tables']]
    out = [f"# Data model: {model}/{m['version']}", '',
           'Every table of the release, as ECSV and FITS (`tables/<table>.ecsv`, `tables/<table>.fits`). '
           'In the ECSV an empty field is a missing value; in the FITS a missing float is NaN, a missing '
           'integer the column\'s TNULL, a missing boolean the null of a FITS logical. '
           'A list is a comma-separated string. Tables join on the columns named in each description.', '']
    for key in tables:
        spec = schema()[key]
        out += [f"## {spec['name']}", '', spec['description'], '', f"Key: {', '.join('`' + k + '`' for k in spec['key'])}.", '',
                '| Column | Type | Unit | Description |', '|---|---|---|---|']
        cols = [*(spec.get('columns') or []), *(spec.get('extract') or [])]
        cols += [{**f, 'name': f"<{'band' if key == 'photometry' else 'key'}>_{f['name']}"} for f in (spec.get('wide') or {}).get('fields') or []]
        for c in cols:
            desc = c['description']
            if c.get('values'):
                desc += " Values: " + '; '.join(f"{k} = {v}" for k, v in c['values'].items()) + '.'
            typ = 'string (list)' if c['type'] == 'list' else c['type']
            out.append(f"| `{c['name']}` | {typ} | {c.get('unit') or ''} | {desc.replace('|', '/')} |")
        out.append('')
        # A bitmask's bits are a list of their own: too long for a description.
        for c in cols:
            if c.get('bits'):
                out += [f"### Bits of `{spec['name']}.{c['name']}`", '', '| Value | Meaning |', '|---|---|',
                        *(f"| {k} | {v.replace('|', '/')} |" for k, v in c['bits'].items()), '']
    return '\n'.join(out)


def data_model_version(model: str) -> int:
    return json.loads(SCHEMA_PATH.read_text(encoding='utf-8'))['_models'][model]['version']


def data_model_json(model: str) -> dict:
    """The data model as data: ``{model, version, tables: {name: declaration}}``,
    the declarations of ``dr_tables.json`` for the tables of *model*."""
    m = json.loads(SCHEMA_PATH.read_text(encoding='utf-8'))['_models'][model]
    tables = {v['name']: v for k, v in schema().items() if k in m['tables']}
    return {'model': model, 'version': m['version'], 'tables': tables}


def parse_json_lines(data: bytes | str) -> list[dict]:
    text = data.decode('utf-8') if isinstance(data, bytes) else data
    return [json.loads(line) for line in text.split('\n') if line.strip()]
