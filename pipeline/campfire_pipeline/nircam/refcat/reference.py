"""
The field reference catalog: what every filter outside the reference filters is
aligned to.

``cfpipe nircam reference --field X`` (``orchestrate.run_reference``) builds it
from the field's own data:

1. the reference filters (``[<field>.align.reference].filters``, one or
   several; the LW broad bands by default) are aligned to the *absolute*
   catalog (Legacy Surveys / Gaia / HSC, ``cfpipe nircam refcat query``),
   which only places the field on the sky;
2. with ``tie = true`` their visits are tied to each other
   (``align/tie.py``) and re-aligned to the tie's consensus positions; with
   ``tie = false`` this stage is skipped and each visit keeps its own fit to
   the absolute catalog;
3. the reference filters are combined into mosaics;
4. the mosaics are stacked with inverse-variance weights, sources are
   extracted from the stack (``refcat/extract.py``) and merged with the
   absolute catalog (:func:`merge_with_absolute`);
5. every other filter is aligned to the result, ``<field>_reference.ecsv``.

This module holds the pieces of stage 4 and the settings; the staging lives in
``orchestrate.run_reference``. The catalog is built once and then kept: later
exclusions, masks or new exposures do not rebuild it (that would move the WCS
of every aligned exposure); ``cfpipe nircam reference --overwrite`` does.
"""

import glob
import os
import re

import astropy.units as u
import numpy as np
from astropy.coordinates import SkyCoord
from astropy.io import fits
from astropy.table import Table

from campfire_pipeline.common.io import log
from campfire_pipeline.nircam.refcat.io import has_proper_motion
from campfire_pipeline.nircam.refcat.merge import merge_refcats

DEFAULTS = dict(
    enabled=False,
    absolute='',              # absolute catalog file; '' -> [<field>.align].refcat
    filters=['f277w', 'f356w', 'f444w'],
    tie=True,                 # tie the visits of the reference filters first
    catalog='',               # output name; '' -> <field>_reference.ecsv
    snr_thresh=3.0,           # extraction: per-pixel S/N detection threshold
    minarea=15,               # extraction: connected pixels above the threshold
    snr_min=10.0,             # extraction: integrated S/N kept
    mag_range=[],             # extraction: [min, max] AB, [] = no cut
    merge_radius=3.0,         # arcsec; an absolute row this close to an
                              #   extracted source is dropped
    keep_stars=True,          # absolute rows with a proper motion keep their
                              #   catalog position and motion
    tile_radius=0.2,          # arcsec; same source extracted from two tiles
)


def settings(align_cfg):
    """``[nircam.align.reference]`` over :data:`DEFAULTS`, ``filters`` as a
    lower-case list (a single name is accepted)."""
    cfg = {**DEFAULTS, **(align_cfg.get('reference') or {})}
    filters = cfg.get('filters') or []
    if isinstance(filters, str):
        filters = [filters]
    cfg['filters'] = [str(f).lower() for f in filters]
    return cfg


def catalog_name(align_cfg, field_name):
    """File name of the field reference catalog in the astrometric-catalog
    directory: ``[<field>.align.reference].catalog`` or
    ``<field>_reference.ecsv``."""
    return settings(align_cfg)['catalog'] or f"{field_name}_reference.ecsv"


def absolute_name(align_cfg):
    """File name of the absolute catalog: ``[<field>.align.reference].absolute``
    or, when unset, ``[<field>.align].refcat``."""
    return settings(align_cfg)['absolute'] or align_cfg.get('refcat')


# ---------------------------------------------------------------------------
# mosaics
# ---------------------------------------------------------------------------

_SCALE_RE = re.compile(r'_(\d+)mas_')


def find_mosaic(field, filter_name, tile):
    """``(sci, err)`` paths of the full-depth mosaic of *filter_name* on
    *tile* at its finest pixel scale, or ``None`` when there is none.

    Full depth only: a mosaic of one epoch carries the epoch name after the
    tile and does not match.
    """
    pattern = os.path.join(
        field.filter_dir(filter_name.lower()),
        f"mosaic_nircam_{filter_name.lower()}_{field.name}_*mas_{tile}_sci.fits")
    found = []
    for sci in glob.glob(pattern):
        err = sci[:-len('_sci.fits')] + '_err.fits'
        m = _SCALE_RE.search(os.path.basename(sci))
        if m and os.path.exists(err):
            found.append((int(m.group(1)), sci, err))
    if not found:
        return None
    _, sci, err = min(found)
    return sci, err


def stack_mosaics(pairs, out_sci, out_err):
    """Inverse-variance stack of mosaics on one pixel grid.

    *pairs* is a list of ``(sci, err)`` paths. Each pixel of the stack is
    ``sum(sci / err**2) / sum(1 / err**2)`` over the mosaics that have a finite
    value and a positive error there, with error ``sum(1 / err**2) ** -0.5``;
    a pixel no mosaic covers is NaN. The header (WCS, units, pixel area) is
    the first mosaic's. With one pair the stack is that mosaic.

    Raises ``ValueError`` when the mosaics are not on the same grid.
    """
    num = den = header = None
    for sci_path, err_path in pairs:
        with fits.open(sci_path, memmap=True) as hs, \
                fits.open(err_path, memmap=True) as he:
            hdu = next(h for h in hs if h.data is not None)
            ehdu = next(h for h in he if h.data is not None)
            if header is None:
                header = hdu.header.copy()
                num = np.zeros(hdu.data.shape, np.float32)
                den = np.zeros(hdu.data.shape, np.float32)
            if hdu.data.shape != num.shape or ehdu.data.shape != num.shape:
                raise ValueError(
                    f"reference stack: {os.path.basename(sci_path)} is "
                    f"{hdu.data.shape}, expected {num.shape}; the reference "
                    f"filters must share one mosaic grid per tile.")
            # In row blocks: the temporaries stay small beside the two sums.
            step = max(1, (1 << 26) // max(1, num.shape[1]))
            for y0 in range(0, num.shape[0], step):
                sl = slice(y0, y0 + step)
                s = np.asarray(hdu.data[sl], np.float32)
                e = np.asarray(ehdu.data[sl], np.float32)
                ok = np.isfinite(s) & np.isfinite(e) & (e > 0)
                w = np.zeros(s.shape, np.float32)
                w[ok] = 1.0 / e[ok] ** 2
                num[sl] += np.where(ok, s, 0) * w
                den[sl] += w
    if header is None:
        raise ValueError("reference stack: no mosaics given")
    covered = den > 0
    with np.errstate(divide='ignore', invalid='ignore'):
        sci = np.where(covered, num / den, np.nan).astype(np.float32)
        del num
        err = np.where(covered, den ** -0.5, np.nan).astype(np.float32)
    del den
    for key in ('EXTNAME', 'EXTVER'):
        header.remove(key, ignore_missing=True)
    header['HISTORY'] = ('inverse-variance stack of: '
                         + ', '.join(os.path.basename(p) for p, _ in pairs))
    os.makedirs(os.path.dirname(os.path.abspath(out_sci)), exist_ok=True)
    fits.PrimaryHDU(sci, header).writeto(out_sci, overwrite=True)
    fits.PrimaryHDU(err, header).writeto(out_err, overwrite=True)
    return out_sci, out_err


# ---------------------------------------------------------------------------
# merge
# ---------------------------------------------------------------------------

def _stars(absolute):
    """Rows of the absolute catalog with a finite, non-zero proper motion."""
    if not has_proper_motion(absolute):
        return np.zeros(len(absolute), bool)

    def col(name):
        c = absolute[name]
        return np.asarray(c.filled(np.nan) if hasattr(c, 'filled') else c, float)

    pmra, pmdec, epoch = col('pmra'), col('pmdec'), col('ref_epoch')
    return (np.isfinite(pmra) & np.isfinite(pmdec) & np.isfinite(epoch)
            & ((pmra != 0) | (pmdec != 0)))


def merge_tiles(tables, radius_arcsec):
    """One table from the per-tile extractions; a source two tiles both
    extracted (their overlap) is kept once, from the earlier tile."""
    tables = [t for t in tables if len(t)]
    if not tables:
        return Table(names=('RA', 'DEC', 'mag', 'mag_err'))
    if len(tables) == 1:
        return tables[0]
    merged, _ = merge_refcats(tables, match_radius=radius_arcsec * u.arcsec)
    merged.remove_column('source')
    return merged


def merge_with_absolute(extracted, absolute, *, merge_radius=3.0,
                        keep_stars=True):
    """Merge the sources extracted from the field's own mosaics with the
    absolute catalog.

    Inside the mosaics the extracted position is used and an absolute row
    within *merge_radius* arcsec of an extracted source is dropped; absolute
    rows with no extracted source that close (outside the mosaics, mostly) are
    kept, so filters that reach beyond the reference filters still have
    something to align to. With *keep_stars*, absolute rows that carry a
    proper motion come first instead: they keep their catalog position and
    motion (align moves them to each exposure's epoch), and an extracted
    source within *merge_radius* of one is dropped. A star is saturated or
    has moved in the mosaics, so its extracted position is the worse one.

    Returns ``(table, info)``; the ``source`` column says where a row is from
    (``star``, ``mosaic``, ``absolute``) and *info* carries the counts and the
    offset of the extracted sources from the absolute rows they replaced.
    """
    star = _stars(absolute) if keep_stars else np.zeros(len(absolute), bool)
    parts, labels = [], []
    if star.any():
        parts.append(absolute[star]); labels.append('star')
    parts.append(extracted); labels.append('mosaic')
    parts.append(absolute[~star]); labels.append('absolute')
    merged, info = merge_refcats(parts, labels=labels,
                                 match_radius=merge_radius * u.arcsec)
    info = {'merge_radius_arcsec': merge_radius, 'keep_stars': bool(keep_stars),
            'n_extracted': len(extracted), 'n_absolute': len(absolute),
            'n_total': len(merged),
            'n_by_source': {lab: int(np.sum(merged['source'] == lab))
                            for lab in labels}}
    info.update(offset_from_absolute(extracted, absolute[~star]))
    return merged, info


def offset_from_absolute(extracted, absolute, radius_arcsec=0.3):
    """Where the extracted sources sit against the stationary absolute rows:
    median offset (extracted minus absolute, mas, along RA and Dec) and the
    scatter per axis, over mutual matches within *radius_arcsec*."""
    out = {'absolute_matches': 0}
    if not len(extracted) or not len(absolute):
        return out
    a = SkyCoord(np.asarray(extracted['RA'], float),
                 np.asarray(extracted['DEC'], float), unit='deg')
    b = SkyCoord(np.asarray(absolute['RA'], float),
                 np.asarray(absolute['DEC'], float), unit='deg')
    idx, d2d, _ = a.match_to_catalog_sky(b)
    back, _, _ = b.match_to_catalog_sky(a)
    ok = (d2d < radius_arcsec * u.arcsec) & (back[idx] == np.arange(len(a)))
    if ok.sum() < 5:
        out['absolute_matches'] = int(ok.sum())
        return out
    dra, ddec = a[ok].spherical_offsets_to(b[idx[ok]])
    dx, dy = -dra.to_value(u.mas), -ddec.to_value(u.mas)
    mad = lambda v: float(1.4826 * np.median(np.abs(v - np.median(v))))
    out.update(absolute_matches=int(ok.sum()),
               absolute_offset_mas=[round(float(np.median(dx)), 2),
                                    round(float(np.median(dy)), 2)],
               absolute_scatter_mas=[round(mad(dx), 1), round(mad(dy), 1)])
    return out


def log_summary(field_name, info):
    """One line on the finished catalog and one on where it sits."""
    n = info['n_by_source']
    log(f"reference[{field_name}]: {info['n_total']} rows "
        f"({n.get('mosaic', 0)} from the mosaics, {n.get('star', 0)} stars, "
        f"{n.get('absolute', 0)} absolute rows with no source within "
        f"{info['merge_radius_arcsec']:g} arcsec)")
    if 'absolute_offset_mas' in info:
        ox, oy = info['absolute_offset_mas']
        sx, sy = info['absolute_scatter_mas']
        log(f"reference[{field_name}]: extracted minus absolute over "
            f"{info['absolute_matches']} sources: ({ox:+.1f}, {oy:+.1f}) mas, "
            f"scatter ({sx:.0f}, {sy:.0f}) mas per source")
