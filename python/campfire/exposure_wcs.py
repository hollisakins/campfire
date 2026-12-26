"""The WCS of an imaging exposure, as a row of numbers and back.

``read_wcs`` takes it from an open exposure file, for the deploy to record
(``exposure_wcs`` and ``wcs_lookup_tables`` in the database), and ``to_wcs``
makes an ``astropy.wcs.WCS`` of a row of ``catalog.exposures``.

What is read is the FITS WCS of the ``SCI`` header. For a JWST exposure that is
the TAN-SIP fit the pipeline writes from the file's own gwcs after every solve:
on 18 aligned NIRCam and MIRI exposures the two agree to 5e-7 pixel. An ACS
exposure adds lookup tables (``WCSDVARR``, ``D2IMARR``), the same for every
exposure of a chip and filter, so they are kept apart, each once, under the
digest of its content.

The inverse SIP polynomial (``AP``, ``BP``) is not kept: ``all_world2pix``
inverts the distortion itself, more exactly.
"""

from __future__ import annotations

import hashlib
from typing import Mapping, NamedTuple, Optional

import numpy as np

#: The columns of ``exposure_wcs`` that ``read_wcs`` fills and ``to_wcs`` reads.
LINEAR = ('crpix1', 'crpix2', 'crval1', 'crval2', 'cd1_1', 'cd1_2', 'cd2_1', 'cd2_2')
_TABLE_CARDS = ('crpix1', 'crpix2', 'crval1', 'crval2', 'cdelt1', 'cdelt2')
# distortion -> (row column, header keyword, record keyword, extension)
_LOOKUPS = {'cpdis_tables': ('CPDIS', 'DP', 'WCSDVARR'),
            'd2im_tables': ('D2IMDIS', 'D2IM', 'D2IMARR')}


#: Every WCS column of ``exposure_wcs``, ``exposures`` and ``mosaic_inputs``.
WCS_COLUMNS = ('naxis1', 'naxis2', 'ctype1', 'ctype2', *LINEAR, 'a_order', 'b_order', 'sip_a', 'sip_b',
               'cpdis_tables', 'd2im_tables', 'footprint')


class ExposureWCS(NamedTuple):
    row: dict      #: the WCS columns of ``exposure_wcs``
    tables: dict   #: ``{table_id: row}`` of the ``wcs_lookup_tables`` it names


def lookup_hdus(hdul) -> dict:
    """``{'cpdis_tables': [hdu, hdu], ...}``: the lookup tables the SCI header
    names, one per axis (None for an axis without); empty for a WCS without any."""
    header = hdul['SCI'].header
    out = {}
    for column, (kind, record, extname) in _LOOKUPS.items():
        named = [axis for axis in (1, 2) if f'{kind}{axis}' in header]
        for axis in named:
            if str(header[f'{kind}{axis}']).strip().lower() != 'lookup':
                raise ValueError(f'{kind}{axis} is {header[f"{kind}{axis}"]!r}, not a lookup table')
        if named:
            out[column] = [hdul[extname, int(header.get(f'{record}{axis}.EXTVER', axis))] if axis in named else None
                           for axis in (1, 2)]
    return out


def lookup_table_row(hdu) -> dict:
    """One ``wcs_lookup_tables`` row: the table, under the digest of its content."""
    data = np.ascontiguousarray(hdu.data, dtype='<f4')
    if data.ndim != 2 or not np.isfinite(data).all():
        raise ValueError(f'{hdu.name} {hdu.ver} is not a finite 2D table')
    cards = {k: float(hdu.header.get(k.upper(), 1.0 if k.startswith('cdelt') else 0.0)) for k in _TABLE_CARDS}
    h = hashlib.sha256(b'campfire-wcs-table-1\n')
    h.update(f'{data.shape}|{[cards[k] for k in _TABLE_CARDS]!r}\n'.encode())
    h.update(data.tobytes())
    return {'table_id': f'sha256:{h.hexdigest()}', 'naxis1': data.shape[1], 'naxis2': data.shape[0],
            **cards, 'table_values': data.ravel().tolist()}


def _cd_matrix(header) -> dict:
    if any(k in header for k in ('CD1_1', 'CD1_2', 'CD2_1', 'CD2_2')):
        return {f'cd{i}_{j}': float(header.get(f'CD{i}_{j}', 0.0)) for i in (1, 2) for j in (1, 2)}
    return {f'cd{i}_{j}': float(header.get(f'CDELT{i}', 1.0)) * float(header.get(f'PC{i}_{j}', float(i == j)))
            for i in (1, 2) for j in (1, 2)}


def _sip(header, axis: str) -> tuple:
    """``(order, coefficients)``: ``{axis}_p_q`` at ``p * (order + 1) + q``."""
    order = header.get(f'{axis}_ORDER')
    if order is None:
        return None, None
    order = int(order)
    return order, [float(header.get(f'{axis}_{p}_{q}', 0.0)) for p in range(order + 1) for q in range(order + 1)]


def read_wcs(hdul) -> ExposureWCS:
    """The WCS of an open exposure. Raises ``ValueError`` for one the columns
    cannot hold (they hold a TAN projection in ICRS with SIP and lookup tables):
    a WCS is recorded whole or not at all."""
    header = hdul['SCI'].header
    ctype = [str(header.get(f'CTYPE{i}', '')).strip() for i in (1, 2)]
    if ctype not in (['RA---TAN', 'DEC--TAN'], ['RA---TAN-SIP', 'DEC--TAN-SIP']):
        raise ValueError(f'unsupported projection {ctype}')
    if str(header.get('RADESYS', 'ICRS')).strip() != 'ICRS':
        raise ValueError(f"unsupported frame {header['RADESYS']!r}")
    if float(header.get('LONPOLE', 180.0)) != 180.0:
        raise ValueError(f"unsupported LONPOLE {header['LONPOLE']}")
    if any(str(header.get(f'CUNIT{i}', 'deg')).strip() != 'deg' for i in (1, 2)):
        raise ValueError('the axes are not in degrees')

    row = {'naxis1': int(header['NAXIS1']), 'naxis2': int(header['NAXIS2']), 'ctype1': ctype[0], 'ctype2': ctype[1],
           **{k: float(header[k.upper()]) for k in LINEAR[:4]}, **_cd_matrix(header)}
    (row['a_order'], row['sip_a']), (row['b_order'], row['sip_b']) = _sip(header, 'A'), _sip(header, 'B')
    if (row['a_order'] is None) != (row['b_order'] is None):
        raise ValueError('SIP coefficients for one axis only')
    if row['a_order'] is not None and not ctype[0].endswith('-SIP'):
        raise ValueError('SIP coefficients without a -SIP projection')

    tables = {}
    for column in _LOOKUPS:
        row[column] = None
    for column, hdus in lookup_hdus(hdul).items():
        rows = [None if hdu is None else lookup_table_row(hdu) for hdu in hdus]
        row[column] = [r and r['table_id'] for r in rows]
        tables.update({r['table_id']: r for r in rows if r})

    if not all(np.isfinite(row[k]) for k in LINEAR) or not np.isfinite((row['sip_a'] or []) + (row['sip_b'] or [])).all():
        raise ValueError('non-finite WCS values')
    row['footprint'] = _footprint(to_wcs(row, tables))
    return ExposureWCS(row, tables)


def _footprint(wcs, n: int = 8) -> list:
    """ra, dec of points around the image's outer edge, *n* a side, from the
    corner of the first pixel.

    Distortion bows the edges: over 85 NIRCam and MIRI exposures by up to 0.45
    arcsec (7 pixels) from the line between two corners, and by 0.007 arcsec
    (0.12 pixel) from the line between two of these points."""
    nx, ny = wcs.pixel_shape
    t, o = np.arange(n) / n, np.zeros(n)
    edge = np.concatenate([np.c_[t, o], np.c_[o + 1, t], np.c_[1 - t, o + 1], np.c_[o, 1 - t]])
    sky = wcs.all_pix2world(edge * [nx, ny] - 0.5, 0)
    if not np.isfinite(sky).all():
        raise ValueError('the edge is not on the sky')
    return np.asarray(sky, dtype=float).ravel().tolist()


def _present(value) -> bool:
    # NaN: a missing number in a FITS table
    return value is not None and not np.ma.is_masked(value) and value == value


def _listed(value) -> list:
    """A list column's values. An ECSV or FITS table holds them as one
    comma-separated string, with ``null`` for a missing one."""
    if isinstance(value, bytes):
        value = value.decode()
    if isinstance(value, str):
        value = [None if v == 'null' else v for v in value.split(',')] if value else []
    return list(value)


def table_ids(row: Mapping) -> list:
    """The ``wcs_lookup_tables`` a row of ``exposures`` or ``mosaic_inputs`` names (HST ACS only)."""
    return sorted({t for column in _LOOKUPS if _present(row[column]) for t in _listed(row[column]) if t})


def to_wcs(row: Mapping, tables: Optional[Mapping] = None):
    """The ``astropy.wcs.WCS`` of a row of ``exposures`` or ``mosaic_inputs``,
    from the database or from a table of a release.

    *tables* holds the ``wcs_lookup_tables`` rows by ``table_id``; only an ACS
    exposure needs them (``Campfire.exposure_wcs`` fetches them). Raises
    ``ValueError`` for a row without a WCS, or naming a table that *tables* lacks.
    """
    from astropy.io import fits
    from astropy.wcs import WCS

    if not _present(row['crpix1']):
        raise ValueError('this exposure has no recorded WCS')
    header = fits.Header()
    header['NAXIS'] = 2
    for key in ('naxis1', 'naxis2'):
        header[key.upper()] = int(row[key])
    header['WCSAXES'], header['RADESYS'] = 2, 'ICRS'
    for i in (1, 2):
        header[f'CTYPE{i}'], header[f'CUNIT{i}'] = str(row[f'ctype{i}']), 'deg'
    for key in LINEAR:
        header[key.upper()] = float(row[key])
    for axis in 'ab':
        if not _present(row[f'{axis}_order']):
            continue
        order = int(row[f'{axis}_order'])
        header[f'{axis.upper()}_ORDER'] = order
        for i, value in enumerate(map(float, _listed(row[f'sip_{axis}']))):
            if value:
                header[f'{axis.upper()}_{i // (order + 1)}_{i % (order + 1)}'] = float(value)

    hdus = [fits.PrimaryHDU()]
    for column, (kind, record, extname) in _LOOKUPS.items():
        if not _present(row[column]):
            continue
        for axis, table_id in enumerate(_listed(row[column]), start=1):
            if table_id is None:
                continue
            table = (tables or {}).get(table_id)
            if table is None:
                raise ValueError(f'the lookup table {table_id} is needed (wcs_lookup_tables)')
            header[f'{kind}{axis}'] = 'LOOKUP'
            for name, value in (('EXTVER', axis), ('NAXES', 2), ('AXIS.1', 1), ('AXIS.2', 2)):
                header.append(fits.Card(f'{record}{axis}', f'{name}: {value}'), end=True)
            data = np.asarray(_listed(table['table_values']), dtype='f4').reshape(int(table['naxis2']), int(table['naxis1']))
            hdu = fits.ImageHDU(data, name=extname, ver=axis)
            for key in _TABLE_CARDS:
                hdu.header[key.upper()] = float(table[key])
            hdus.append(hdu)
    wcs = WCS(header, fits.HDUList(hdus))
    wcs.pixel_shape = (int(row['naxis1']), int(row['naxis2']))
    return wcs
