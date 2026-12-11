"""The photometric-redshift curves of a release: the ``photometry_pz`` table.

The portal's P(z) panel reads a per-object file (``<object>_pz.json``: the
catalog's P(z) on its redshift grid and its best-fit template). A release
does not carry those files; it carries one table with a row per match that
has one, compact enough to sit beside the other tables: the curve over the
redshifts where it has any weight, on a few hundred points, and the template
at a fixed resolution over the rest wavelengths a fit is about (measured on
production, December 2026: 1,751 to 2,001 grid points per file, and
templates of 2,417 to 11,237 points, one of them reaching 10,900 microns).

Rows are read when the bundle is built, from the live files of the release's
public cross-matches (``pz_rows``), like the programs, observations and shutters
tables.
"""
from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor

import numpy as np

from campfire_layout import KeyScheme, Scope, storage_key

PZ_POINTS = 256
#: the template's resolution (wavelength over the spacing of its values)
TEMPLATE_RESOLUTION = 300
#: the rest wavelengths kept: the Lyman limit to the mid-infrared
TEMPLATE_REST_RANGE_UM = (0.09, 10.0)
#: the probability left outside the kept redshift range, on each side
PZ_TAIL = 1e-4


def _round(values, digits: int = 4) -> list[float]:
    """*values* to *digits* significant digits (what a plot can show; keeps the table small)."""
    out = []
    for v in np.asarray(values, dtype=float):
        out.append(0.0 if v == 0 or not np.isfinite(v) else float(f"{v:.{digits}g}"))
    return out


def compact_curve(z, p) -> tuple[float, float, list[float]] | tuple[None, None, None]:
    """P(z) over the range that holds all but ``PZ_TAIL`` of it on each side,
    on at most ``PZ_POINTS`` evenly spaced redshifts. Its values keep the
    catalog's scale.

    Returns the first redshift, the step and the values: value ``i`` is at
    ``first + i * step``, so no redshift array is kept. ``(None, None,
    None)`` for an empty or flat-zero curve."""
    z, p = np.asarray(z, dtype=float), np.asarray(p, dtype=float)
    if z.size < 2 or z.size != p.size:
        return None, None, None
    p = np.where(np.isfinite(p) & (p > 0), p, 0.0)
    total = p.sum()
    if total <= 0:
        return None, None, None
    c = np.cumsum(p) / total
    lo = max(int(np.searchsorted(c, PZ_TAIL)) - 1, 0)
    hi = min(int(np.searchsorted(c, 1 - PZ_TAIL)) + 1, z.size - 1)
    if hi <= lo:
        lo, hi = max(lo - 1, 0), min(hi + 1, z.size - 1)
    n = min(PZ_POINTS, max(hi - lo + 1, 2))
    first, step = float(f"{z[lo]:.7g}"), float(f"{(z[hi] - z[lo]) / (n - 1):.7g}")
    return first, step, _round(np.interp(redshifts(first, step, n), z, p))


def redshifts(first: float, step: float, n: int) -> np.ndarray:
    """The redshifts of a row's ``pz``."""
    return first + step * np.arange(n)


def compact_template(wav, flux, z=None) -> tuple[float, list[float]] | tuple[None, None]:
    """The best-fit template at resolution ``TEMPLATE_RESOLUTION`` over the
    rest wavelengths ``TEMPLATE_REST_RANGE_UM`` (at redshift *z*; the
    observed frame when there is none), clipped to what the catalog's
    template covers.

    Returns the observed wavelength of the first value and the values: value
    ``i`` is at ``first * exp(i / TEMPLATE_RESOLUTION)``, so no wavelength
    array is kept. Each value is the mean of the template over its bin (in
    the logarithm of wavelength), so a line narrower than a bin keeps its
    flux; where the catalog's template is coarser than the grid this is its
    linear interpolation."""
    wav, flux = np.asarray(wav, dtype=float), np.asarray(flux, dtype=float)
    if wav.size < 2 or wav.size != flux.size:
        return None, None
    ok = np.isfinite(wav) & np.isfinite(flux) & (wav > 0)
    wav, flux = wav[ok], flux[ok]
    order = np.argsort(wav)
    wav, flux = wav[order], flux[order]
    keep = np.concatenate(([True], np.diff(wav) > 0))
    wav, flux = wav[keep], flux[keep]
    if wav.size < 2:
        return None, None
    shift = 1.0 + z if z is not None and np.isfinite(z) and z > -1 else 1.0
    lo = max(wav[0], TEMPLATE_REST_RANGE_UM[0] * shift)
    hi = min(wav[-1], TEMPLATE_REST_RANGE_UM[1] * shift)
    if not hi > lo:
        return None, None
    n = max(int(np.floor(np.log(hi / lo) * TEMPLATE_RESOLUTION)), 1)
    edges = np.log(lo) + np.arange(n + 1) / TEMPLATE_RESOLUTION
    # the integral of the piecewise-linear template up to each bin edge
    x = np.log(wav)
    nodes = np.union1d(x, edges)
    nodes = nodes[(nodes >= x[0]) & (nodes <= x[-1])]
    f = np.interp(nodes, x, flux)
    area = np.concatenate(([0.0], np.cumsum(0.5 * (f[1:] + f[:-1]) * np.diff(nodes))))
    at = np.interp(np.clip(edges, x[0], x[-1]), nodes, area)
    first = float(np.exp(edges[0] + 0.5 / TEMPLATE_RESOLUTION))
    return float(f"{first:.7g}"), _round(np.diff(at) * TEMPLATE_RESOLUTION)


def template_wavelengths(first: float, n: int) -> np.ndarray:
    """The observed wavelengths (microns) of a row's ``template_flux``."""
    return first * np.exp(np.arange(n) / TEMPLATE_RESOLUTION)


def pz_row(match: dict, object_name: str, sidecar: dict) -> dict:
    """One ``photometry_pz`` row from a match's export row and its P(z) file."""
    z0, dz, p = compact_curve(sidecar.get('z_grid') or [], sidecar.get('pz') or [])
    z_best = sidecar.get('z_best')
    first, f = compact_template(sidecar.get('template_wav') or [], sidecar.get('template_flux_ujy') or [],
                                z_best if isinstance(z_best, (int, float)) else None)
    return {'match_id': match['match_id'], 'object_id': match.get('object_id'), 'object_name': object_name,
            'catalog_name': match.get('catalog_name'), 'z_best': z_best, 'chi2': sidecar.get('chi2'),
            'z_grid_min': z0, 'z_grid_step': dz, 'pz': p, 'template_wav_min': first,
            'template_resolution': TEMPLATE_RESOLUTION if f is not None else None, 'template_flux': f}


def _missing(err: Exception) -> bool:
    """Whether a read failed because the object is not there."""
    if isinstance(err, KeyError):
        return True
    response = getattr(err, 'response', None) or {}
    code = str(response.get('Error', {}).get('Code', ''))
    return code in ('NoSuchKey', '404', 'NotFound') or response.get('ResponseMetadata', {}).get('HTTPStatusCode') == 404


def pz_rows(s3, bucket: str, matches: list[dict], objects: list[dict], *, workers: int = 16) -> list[dict]:
    """The rows of ``photometry_pz``: one per match of the release's public
    cross-matches that has a P(z) file, in match order. *matches* and
    *objects* are the export rows of the ``catalog_matches`` and ``objects``
    streams (public only, like the bundle). A match whose file is gone is
    left out."""
    name_of = {o['object_id']: o['object_name'] for o in objects}
    wanted = [m for m in matches if m.get('has_pz') and name_of.get(m.get('object_id')) and m.get('field')]

    def read(match: dict) -> dict | None:
        name = name_of[match['object_id']]
        # the layout's object slot holds the object's name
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


def band_rows(matches: list[dict]) -> list[dict]:
    """The rows of ``photometry_bands``: each band of each catalog among the
    release's cross-matches (export rows of the ``catalog_matches`` stream),
    with the wavelength the catalog gives it (the first row that has one), in
    catalog and wavelength order."""
    seen: dict[tuple[str, str], dict] = {}
    for m in matches:
        catalog = m.get('catalog_name')
        for band, b in ((m.get('photometry') or {}).get('bands') or {}).items():
            key = (catalog, band)
            if key in seen and seen[key]['wav'] is not None:
                continue
            seen[key] = {'catalog_name': catalog, 'band': band, 'wav': (b or {}).get('wav'),
                         'wav_min': (b or {}).get('wav_min'), 'wav_max': (b or {}).get('wav_max')}
    return sorted(seen.values(), key=lambda r: (str(r['catalog_name']), r['wav'] if r['wav'] is not None else float('inf'), r['band']))
