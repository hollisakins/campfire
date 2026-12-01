"""A release's tables as ECSV: what a reader downloads.

The export files of a release are JSON Lines (``python/dr-format-v1.md``):
the format the client and the API merge on, with nested columns. A reader
gets each table as ECSV instead, which astropy reads with units and types
(``Table.read(path)``) and which is plain text for everything else. The
columns of each table are declared once, in ``dr_tables.json``:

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


def derived_tables(stream: str) -> list[str]:
    """The tables built from *stream*'s rows besides its own (``lines`` from
    ``line_fits``)."""
    return [k for k, v in schema().items() if isinstance(v, dict) and v.get('from') == stream]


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


def flatten(stream: str, rows: list[dict]) -> tuple[list[dict], list[list[str]]]:
    """``(columns, cells)``: the columns of *stream*'s table for these rows
    (``[{name, datatype, unit}]``) and each row's cells as ECSV text."""
    spec = schema().get(stream) or {'columns': []}
    if spec.get('explode'):
        rows = _explode(spec, rows)
    columns = [{'name': c[0], 'datatype': c[1], 'unit': c[2] if len(c) > 2 else None, 'get': None} for c in spec['columns']]
    for name, path, datatype in spec.get('extract') or []:
        columns.append({'name': name, 'datatype': datatype, 'unit': None, 'get': list(path)})
    wide = spec.get('wide')
    nested = {p[0] for p in ([wide['path']] if wide else []) + [e[1] for e in spec.get('extract') or []]}
    known = {c['name'] for c in columns} | nested | set(spec.get('drop') or [])
    extra = sorted({k for r in rows for k in r} - known)
    for name in extra:
        columns.append({'name': name, 'datatype': _infer([r.get(name) for r in rows]), 'unit': None, 'get': None})
    if wide:
        order: dict[str, float] = {}
        for r in rows:
            for key, entry in (_dig(r, wide['path']) or {}).items():
                at = entry.get(wide['order_by']) if wide.get('order_by') and isinstance(entry, dict) else None
                if key not in order or (order[key] is None and at is not None):
                    order[key] = at
        for key in sorted(order, key=lambda k: (order[k] is None, order[k] or 0, k)):
            for f in wide['fields']:
                columns.append({'name': f"{key}_{f[0]}", 'datatype': f[1], 'unit': f[2] if len(f) > 2 else None,
                                'get': [*wide['path'], key, f[0]]})
    cells = [[_cell(_dig(r, c['get']) if c['get'] else r.get(c['name']), c['datatype']) for c in columns] for r in rows]
    return [{k: c[k] for k in ('name', 'datatype', 'unit')} for c in columns], cells


def _json(v) -> str:
    return json.dumps(v, separators=(',', ':'), ensure_ascii=False)


def to_ecsv(stream: str, rows: list[dict], meta: dict | None = None) -> str:
    """The ECSV text of *stream*'s table. *meta* goes in the header (the
    release and table it is)."""
    columns, cells = flatten(stream, rows)
    head = ['# %ECSV 1.0', '# ---', "# delimiter: ','", '# datatype:']
    for c in columns:
        entry = {'name': c['name']}
        if c['unit']:
            entry['unit'] = c['unit']
        entry['datatype'] = 'string' if c['datatype'] == 'list' else c['datatype']
        head.append('# - ' + _json(entry))
    if meta:
        head.append('# meta: ' + _json(meta))
    head.append('# schema: astropy-2.0')
    head.append(','.join(_quote(c['name']) for c in columns))
    return '\n'.join(head + [','.join(r) for r in cells]) + '\n'


def parse_json_lines(data: bytes | str) -> list[dict]:
    text = data.decode('utf-8') if isinstance(data, bytes) else data
    return [json.loads(line) for line in text.split('\n') if line.strip()]
