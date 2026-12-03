"""The photometric-redshift curves of a release: the ``photometry_pz`` table.

The portal's P(z) panel reads a per-object file (``<object>_pz.json``: the
catalog's P(z) on its redshift grid and its best-fit template). A release
does not carry those files; it carries one table with a row per match that
has one, compact enough to sit beside the other tables: the curve over the
redshifts where it has any weight, the template over the wavelengths an SED
is plotted at, both resampled to a few hundred points (measured on
production, December 2026: 1,751 to 2,001 grid points and 2,417 to 11,237
template points per file, far more than a plot shows).

Rows are read when the bundle is built, from the live files of the release's
public matches (``pz_rows``), like the programs, observations and shutters
tables.
"""
from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor

import numpy as np

from campfire_layout import KeyScheme, Scope, storage_key

PZ_POINTS = 256
TEMPLATE_POINTS = 400
TEMPLATE_RANGE_UM = (0.05, 30.0)
#: the probability left outside the kept redshift range, on each side
PZ_TAIL = 1e-4


def _round(values, digits: int = 4) -> list[float]:
    """*values* to *digits* significant digits (what a plot can show; keeps the table small)."""
    out = []
    for v in np.asarray(values, dtype=float):
        out.append(0.0 if v == 0 or not np.isfinite(v) else float(f"{v:.{digits}g}"))
    return out


def compact_curve(z, p) -> tuple[list[float], list[float]] | tuple[None, None]:
    """P(z) over the range that holds all but ``PZ_TAIL`` of it on each side,
    on at most ``PZ_POINTS`` evenly spaced redshifts. Its values keep the
    catalog's scale. ``(None, None)`` for an empty or flat-zero curve."""
    z, p = np.asarray(z, dtype=float), np.asarray(p, dtype=float)
    if z.size < 2 or z.size != p.size:
        return None, None
    p = np.where(np.isfinite(p) & (p > 0), p, 0.0)
    total = p.sum()
    if total <= 0:
        return None, None
    c = np.cumsum(p) / total
    lo = max(int(np.searchsorted(c, PZ_TAIL)) - 1, 0)
    hi = min(int(np.searchsorted(c, 1 - PZ_TAIL)) + 1, z.size - 1)
    if hi <= lo:
        lo, hi = max(lo - 1, 0), min(hi + 1, z.size - 1)
    grid = np.linspace(z[lo], z[hi], min(PZ_POINTS, max(hi - lo + 1, 2)))
    return _round(grid, 5), _round(np.interp(grid, z, p))


def compact_template(wav, flux) -> tuple[list[float], list[float]] | tuple[None, None]:
    """The best-fit template between ``TEMPLATE_RANGE_UM`` (observed
    wavelength, microns) on at most ``TEMPLATE_POINTS`` wavelengths evenly
    spaced in the logarithm."""
    wav, flux = np.asarray(wav, dtype=float), np.asarray(flux, dtype=float)
    if wav.size < 2 or wav.size != flux.size:
        return None, None
    ok = np.isfinite(wav) & np.isfinite(flux) & (wav > 0)
    wav, flux = wav[ok], flux[ok]
    order = np.argsort(wav)
    wav, flux = wav[order], flux[order]
    lo, hi = max(wav[0], TEMPLATE_RANGE_UM[0]), min(wav[-1], TEMPLATE_RANGE_UM[1])
    if not hi > lo:
        return None, None
    n = min(TEMPLATE_POINTS, int(((wav >= lo) & (wav <= hi)).sum()) or 2)
    grid = np.geomspace(lo, hi, max(n, 2))
    return _round(grid, 5), _round(np.interp(np.log(grid), np.log(wav), flux))


def pz_row(match: dict, object_name: str, sidecar: dict) -> dict:
    """One ``photometry_pz`` row from a match's export row and its P(z) file."""
    z, p = compact_curve(sidecar.get('z_grid') or [], sidecar.get('pz') or [])
    w, f = compact_template(sidecar.get('template_wav') or [], sidecar.get('template_flux_ujy') or [])
    return {'match_id': match['id'], 'object_id': match.get('object_id'), 'object_name': object_name,
            'catalog_name': match.get('catalog_name'), 'z_best': sidecar.get('z_best'), 'chi2': sidecar.get('chi2'),
            'z_grid': z, 'pz': p, 'template_wav': w, 'template_flux': f}


def _missing(err: Exception) -> bool:
    """Whether a read failed because the object is not there."""
    if isinstance(err, KeyError):
        return True
    response = getattr(err, 'response', None) or {}
    code = str(response.get('Error', {}).get('Code', ''))
    return code in ('NoSuchKey', '404', 'NotFound') or response.get('ResponseMetadata', {}).get('HTTPStatusCode') == 404


def pz_rows(s3, bucket: str, photometry: list[dict], objects: list[dict], *, workers: int = 16) -> list[dict]:
    """The rows of ``photometry_pz``: one per match of the release's public
    photometry that has a P(z) file, in match order. *photometry* and
    *objects* are the export rows of those streams (public only, like the
    bundle). A match whose file is gone is left out."""
    name_of = {o['id']: o['object_id'] for o in objects}
    wanted = [m for m in photometry if m.get('has_pz') and name_of.get(m.get('object_id')) and m.get('field')]

    def read(match: dict) -> dict | None:
        name = name_of[match['object_id']]
        key = storage_key('photometry_pz', Scope(field=match['field'], object_id=name), scheme=KeyScheme.CANONICAL)
        try:
            data = s3.get_object(Bucket=bucket, Key=key)['Body'].read()
        except Exception as err:  # noqa: BLE001 - only "not there" is skipped
            if _missing(err):
                return None
            raise
        return pz_row(match, name, json.loads(data))

    with ThreadPoolExecutor(max_workers=workers) as pool:
        rows = [r for r in pool.map(read, wanted) if r is not None]
    return sorted(rows, key=lambda r: r['match_id'])


def band_rows(photometry: list[dict]) -> list[dict]:
    """The rows of ``photometry_bands``: each band of each catalog among the
    release's photometry rows, with the wavelength the catalog gives it (the
    first row that has one), in catalog and wavelength order."""
    seen: dict[tuple[str, str], dict] = {}
    for m in photometry:
        catalog = m.get('catalog_name')
        for band, b in ((m.get('photometry') or {}).get('bands') or {}).items():
            key = (catalog, band)
            if key in seen and seen[key]['wav'] is not None:
                continue
            seen[key] = {'catalog_name': catalog, 'band': band, 'wav': (b or {}).get('wav'),
                         'wav_min': (b or {}).get('wav_min'), 'wav_max': (b or {}).get('wav_max')}
    return sorted(seen.values(), key=lambda r: (str(r['catalog_name']), r['wav'] if r['wav'] is not None else float('inf'), r['band']))
