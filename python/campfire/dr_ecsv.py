"""A release's tables as ECSV: what a reader downloads.

The export files of a release are JSON Lines (``python/dr-format-v1.md``):
the format the client and the API merge on, with nested columns. A reader
gets each table as ECSV instead, which astropy reads with units and types
(``Table.read(path)``) and which is plain text for everything else. The
tables and their columns are those of the data model (``campfire/model.json``,
read through ``campfire.model``): type, unit and description of every column,
and for each table how its rows are made from the export rows of a stream or
by a builder. ``data_model_markdown`` and ``data_model_json`` write the
documents a release carries.

* A list column becomes a comma-separated string of its values; a timestamp
  is the ISO 8601 text the export row holds.
* Line fits are two tables: ``line_fits``, one row per fit, and ``lines``,
  one row per fit and emission line (a long table: its columns do not depend
  on which lines the release happens to hold).
* Cross-matches are three: ``catalog_matches``, one row per match,
  ``photometry``, one row per match and band, and ``photometry_wide``, one
  row per match with a set of columns per band (``<band>_flux``,
  ``<band>_flux_err``), empty where a row lacks the band.
* A key of an export row (or of a builder's row) that the model neither reads
  nor drops fails the build (:class:`UnknownKeys`): a new key is documented in
  the model, or dropped there, before a release can carry it.

This is the only writer: the tables are built once with the release and the
release page redirects to them. ``tests/data/dr_ecsv_fixture.json`` pins the
text. Numbers are written with shortest round-trip digits and no ``.0``
(``format_number``), independent of the language's float repr.
"""
from __future__ import annotations

import json
from decimal import Decimal

from . import model as M


class UnknownKeys(ValueError):
    """Rows hold keys the data model neither reads nor drops (the message names
    the stream or builder, the table and the keys)."""


def source_of(table: str) -> str:
    """What a table's rows come from, as a message names it: ``stream <s>`` or ``builder <b>``."""
    stream, builder = M.stream_of(table), M.builder_of(table)
    return f"stream {stream}" if stream else f"builder {builder}" if builder else f"table {table}"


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


def list_text(v) -> str:
    """A list value as the comma-separated string every format writes."""
    return ','.join(_text(x) for x in v) if isinstance(v, list) else _text(v)


def _cell(v, type_: str) -> str:
    """One value of a column of model type *type_* as ECSV text; a missing value is an empty field."""
    if v is None:
        return ''
    if M.is_list(type_):
        return _quote(list_text(v))
    datatype = M.ecsv_type(type_)
    if datatype == 'string':
        return _quote(_text(v))
    if datatype == 'bool':
        return 'True' if v else 'False'
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return format_number(v)
    return _quote(_text(v))


def _column(name: str, type_: str, unit, description) -> dict:
    return {'name': name, 'type': type_, 'datatype': M.ecsv_type(type_), 'unit': unit, 'description': description}


def table_values(table: str, rows: list[dict]) -> tuple[list[dict], list[list]]:
    """``(columns, values)`` of model table *table* made from *rows* (the
    export rows of its stream, or its builder's rows): the columns
    (``[{name, type, datatype, unit, description}]``, ``type`` the model's,
    ``datatype`` the ECSV one) and each row's values (``None`` where missing).
    Every format is written from this. Raises :class:`UnknownKeys` for a row
    key the model neither reads nor drops."""
    shaped = M.shape(table, rows)
    unknown = M.unknown_keys(table, shaped)
    if unknown:
        raise UnknownKeys(f"{source_of(table)} (table {table}): keys the data model neither reads nor drops: "
                          f"{', '.join(unknown)}. Describe them in model/model.json or drop them there.")
    columns = [_column(c.name, c.type, c.unit, c.description) for c in M.columns(table)]
    for key in M.wide_keys(table, shaped):
        for f in M.wide_fields(table):
            columns.append(_column(f"{key}_{f['name']}", f['type'], f.get('unit'), f.get('description')))
    projected = M.project(table, shaped)
    return columns, [[r.get(c['name']) for c in columns] for r in projected]


def cells(columns: list[dict], values: list[list]) -> list[list[str]]:
    """Each row's values (as :func:`table_values` gives them) as ECSV text."""
    return [[_cell(v, c['type']) for v, c in zip(row, columns)] for row in values]


def flatten(table: str, rows: list[dict]) -> tuple[list[dict], list[list[str]]]:
    """``(columns, cells)``: the table's columns and each row's cells as ECSV text."""
    columns, values = table_values(table, rows)
    return columns, cells(columns, values)


def _json(v) -> str:
    return json.dumps(v, separators=(',', ':'), ensure_ascii=False)


def data_model_of(table: str) -> str | None:
    """``<model>/<version>`` of the first data model that lists *table*."""
    name = M.model_of_table(table)
    return M.model_tag(name) if name else None


def to_ecsv(table: str, rows: list[dict], meta: dict | None = None) -> str:
    """The ECSV text of model table *table* made from *rows*. *meta* goes in
    the header (the release and table it is). Each column carries its unit
    and description."""
    return ecsv_text(*table_values(table, rows), meta)


def ecsv_text(columns: list[dict], values: list[list], meta: dict | None = None) -> str:
    """The ECSV text of a table as :func:`table_values` gives it."""
    head = ['# %ECSV 1.0', '# ---', "# delimiter: ','", '# datatype:']
    for c in columns:
        entry = {'name': c['name']}
        if c['unit']:
            entry['unit'] = c['unit']
        entry['datatype'] = c['datatype']
        if c['description']:
            entry['description'] = c['description']
        head.append('# - ' + _json(entry))
    if meta:
        head.append('# meta: ' + _json(meta))
    head.append('# schema: astropy-2.0')
    head.append(','.join(_quote(c['name']) for c in columns))
    return '\n'.join(head + [','.join(r) for r in cells(columns, values)]) + '\n'


def undocumented(model: str | None = None) -> list[str]:
    """Release columns without a description or without an explicit unit
    (``null`` for a dimensionless one), and release tables without a
    description, a key or a recipe (a stream or a builder): the build of a
    release fails on any."""
    bad = []
    for name in M.release_tables(model):
        t = M.table(name)
        for c in [*t['columns'], *M.wide_fields(name)]:
            if not (c.get('description') or '').strip() or 'unit' not in c:
                bad.append(f"{name}.{c.get('name')}")
        if not (t.get('description') or '').strip() or not t.get('key'):
            bad.append(f"{name} (table description or key)")
        if not (M.stream_of(name) or M.builder_of(name)):
            bad.append(f"{name} (no release recipe: a stream or a builder)")
    return bad


def _type_label(type_: str) -> str:
    return f"list of {M.element_type(type_)}" if M.is_list(type_) else type_


def _model_columns(name: str) -> list[dict]:
    """The declared columns of release table *name*, then a wide table's
    per-band template columns (``<band>_<field>``), as the model states them."""
    t = M.table(name)
    cols = [c for c in t['columns'] if M.RELEASE in c.get('surfaces', t['surfaces'])]
    return cols + [{**f, 'name': f"<band>_{f['name']}"} for f in M.wide_fields(name)]


def data_model_markdown(model: str) -> str:
    """The data-model document of *model* (``spectroscopy``, ``imaging-field``):
    every table of a release and every column with its type, unit and
    description. A release carries it (``docs/data-model.md`` of the bundle)."""
    out = [f"# Data model: {M.model_tag(model)}", '',
           'Every table of the release, as ECSV and FITS (`tables/<table>.ecsv`, `tables/<table>.fits`). '
           'In the ECSV an empty field is a missing value; in the FITS a missing float is NaN, a missing '
           'integer the column\'s TNULL, a missing boolean the null of a FITS logical. '
           'A list is a comma-separated string of its values, and a timestamp an ISO 8601 date and time '
           'with its UTC offset. Tables join on the columns named in each description.', '']
    for name in M.release_tables(model):
        t = M.table(name)
        out += [f"## {name}", '', t['description'], '', f"Key: {', '.join('`' + k + '`' for k in t['key'])}.", '',
                '| Column | Type | Unit | Description |', '|---|---|---|---|']
        cols = _model_columns(name)
        for c in cols:
            desc = c['description']
            if c.get('values'):
                desc += " Values: " + '; '.join(f"{k} = {v}" for k, v in c['values'].items()) + '.'
            out.append(f"| `{c['name']}` | {_type_label(c['type'])} | {c.get('unit') or ''} | {desc.replace('|', '/')} |")
        out.append('')
        # A bitmask's bits are a list of their own: too long for a description.
        for c in cols:
            if c.get('bits'):
                out += [f"### Bits of `{name}.{c['name']}`", '', '| Value | Meaning |', '|---|---|',
                        *(f"| {k} | {v.replace('|', '/')} |" for k, v in c['bits'].items()), '']
    return '\n'.join(out)


def data_model_version(model: str) -> int:
    return M.model_version(model)


_COLUMN_KEYS = ('name', 'type', 'unit', 'description', 'values', 'bits', 'references')


def data_model_json(model: str) -> dict:
    """The data model as data: ``{model, version, tables: {name: declaration}}``,
    each release table of *model* as the model states it for a reader:
    ``{name, description, key, data_models, surfaces, columns}`` (a column:
    ``name, type, unit, description`` and its ``values`` / ``bits`` /
    ``references`` when it has them), and for a wide table ``wide.fields``
    (the per-band columns). The release's index schema is loaded with it
    (``dr_index.py``)."""
    tables = {}
    for name in M.release_tables(model):
        t = M.table(name)
        cols = [c for c in t['columns'] if M.RELEASE in c.get('surfaces', t['surfaces'])]
        decl = {'name': name, 'description': t['description'], 'key': list(t['key']),
                'data_models': list(t['models']), 'surfaces': list(t['surfaces']),
                'columns': [{k: c[k] for k in _COLUMN_KEYS if k in c} for c in cols]}
        if M.wide_fields(name):
            decl['wide'] = {'fields': [{k: f[k] for k in ('name', 'type', 'unit', 'description') if k in f}
                                       for f in M.wide_fields(name)]}
        tables[name] = decl
    return {'model': model, 'version': M.model_version(model), 'tables': tables}


def parse_json_lines(data: bytes | str) -> list[dict]:
    text = data.decode('utf-8') if isinstance(data, bytes) else data
    return [json.loads(line) for line in text.split('\n') if line.strip()]
