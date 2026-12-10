"""A release table as a FITS binary table.

The same table as its ECSV (``dr_ecsv.py``): same columns, order, units and
descriptions, from the same declaration (``dr_tables.json``). One file per
table: an empty primary HDU naming the release, the table and its data model
(``RELEASE``, ``TABLE``, ``DATAMODL``), then one binary table whose
``EXTNAME`` is the table's name.

Written with ``astropy.io.fits`` column by column and not through
``Table.write``: that writer picks 999999 as the null of an integer column (a
real identifier), writes a missing boolean as True, and carries descriptions
in an astropy-only YAML block. Here:

* a missing float is NaN;
* a missing integer is ``TNULLn`` = -2^63;
* a missing boolean is the FITS null of a logical (a zero byte). astropy reads
  it as False with a warning; the ECSV keeps it an empty field;
* a missing string is empty; a list is the comma-separated string the ECSV has;
* units are FITS unit strings (``TUNITn``); the description is ``TCOMMn``.

The bytes are deterministic (no date, no checksum cards), so the same table
gives the same file.
"""
from __future__ import annotations

import io

from .dr_ecsv import list_text, table_name, table_values

INT_NULL = -2 ** 63


def _fits_unit(unit: str | None) -> str | None:
    if not unit:
        return None
    from astropy import units as u
    return u.Unit(unit).to_string('fits')


def _column(fits, np, c: dict, values: list):
    """``(fits.Column, rows whose boolean is missing)`` for one table column."""
    kind, missing = c['datatype'], []
    if kind == 'float64':
        fmt, null = 'D', None
        arr = np.array([np.nan if v is None else float(v) for v in values], dtype='f8')
    elif kind == 'int64':
        fmt, null = 'K', INT_NULL
        arr = np.array([INT_NULL if v is None else int(v) for v in values], dtype='i8')
    elif kind == 'bool':
        fmt, null = 'L', None
        arr = np.array([bool(v) for v in values], dtype=bool)
        missing = [i for i, v in enumerate(values) if v is None]
    else:
        text = ['' if v is None else list_text(v) if kind == 'list' else v if isinstance(v, str) else list_text(v)
                for v in values]
        raw = [t.encode('utf-8') for t in text]
        width = max([len(b) for b in raw] + [1])
        fmt, null = f'{width}A', None
        arr = np.array(raw, dtype=f'S{width}')
    return fits.Column(name=c['name'], format=fmt, unit=_fits_unit(c['unit']), null=null, array=arr), missing


def to_fits(stream: str, rows: list[dict], meta: dict | None = None) -> bytes:
    """The FITS bytes of *stream*'s table. *meta* (``release``, ``table``,
    ``data_model``) goes in the primary header."""
    import numpy as np
    from astropy.io import fits

    columns, values = table_values(stream, rows)
    built = [_column(fits, np, c, [row[i] for row in values]) for i, c in enumerate(columns)]
    hdu = fits.BinTableHDU.from_columns([col for col, _ in built], name=table_name(stream))
    for i, c in enumerate(columns, start=1):
        if c['description']:
            hdu.header[f'TCOMM{i}'] = c['description']
    primary = fits.PrimaryHDU()
    for key, name, comment in (('RELEASE', 'release', 'CAMPFIRE data release'), ('TABLE', 'table', 'table of the release'),
                               ('DATAMODL', 'data_model', 'data model of the table')):
        if (meta or {}).get(name):
            primary.header[key] = (meta[name], comment)
    out = io.BytesIO()
    fits.HDUList([primary, hdu]).writeto(out)
    data = bytearray(out.getvalue())
    # a missing boolean: the FITS null of a logical, written into the row's byte
    if any(missing for _, missing in built) and values:
        header_len = len(primary.header.tostring()) + len(hdu.header.tostring())
        row_len, fields = hdu.header['NAXIS1'], hdu.data.dtype.fields
        body = row_len * len(values)
        if header_len % 2880 or len(data) != header_len + body + (-body % 2880):
            raise ValueError(f"unexpected FITS layout writing {table_name(stream)}")
        for col, missing in built:
            offset = fields[col.name][1]
            for i in missing:
                if data[header_len + i * row_len + offset] not in (ord('T'), ord('F')):
                    raise ValueError(f"unexpected FITS layout writing {table_name(stream)}.{col.name}")
                data[header_len + i * row_len + offset] = 0
    return bytes(data)
