"""
Align a filter with another filter's per-visit corrections.

A filter with too few sources per exposure cannot be fitted to the catalog on
its own (SMILES F2550W: about one detection per exposure). Its exposures
were taken in the same visits as the other filters', on the same guide star,
so they share the visit's pointing error. This module measures, for every
visit of a **donor** filter that align has solved, the one linear map that
takes the donor's original WCS to its aligned one, and applies that map to the
**borrower**'s exposures of the same visit.

What is passed on is the visit's correction, nothing else: the borrower keeps
its own distortion and boresight. A constant offset between the two filters
that the reference files do not carry is therefore not corrected (on SMILES
the visit corrections of F560W to F1500W agree to about 10 mas; F2100W sits
about 60 mas from them, which Alberts et al. 2024 also report).

The donor's map of a visit is fitted, in the tangent plane, to the
displacement of a grid of pixels of all its exposures in the visit (original
WCS from ``ALGN_BAK``, aligned WCS as the file carries it). An exposure whose
own displacement is far from the visit's (a pointing glitch of that exposure
alone) is left out. The map has the form of a visit-tie map (``tiemap.py``)
and is applied the same way.

A borrower exposure is stamped ``CFP_ALGN = 'borrowed=<donor> m=<hash>'``,
where the hash is of the map, so a donor that is re-aligned to a different
solution is borrowed again and one that is not leaves the borrower untouched.
A visit the donor has no solution for is stamped ``NOT_ALIGNED``, like any
exposure align could not solve.

Only the orchestration decides who borrows from whom; nothing here is specific
to an instrument.
"""

import hashlib
import json
import os
import warnings

import numpy as np
from astropy.io import fits

from campfire_pipeline.common.io import log
from campfire_pipeline.imaging.align import tiemap
from campfire_pipeline.imaging.align.apply import (
    ALGN_BAK_EXTNAME, ALGN_DIAG_COMMENTS, ALGN_UNDEF, NOT_ALIGNED_SENTINEL,
    _deserialize_gwcs_from_hdu, _stamp_algn, _write_solution,
)
from campfire_pipeline.imaging.align.tie import _project

BORROWED_PREFIX = 'borrowed='


def visit_of(path):
    """``jwPPPPPOOOVVV`` of an exposure: program, observation and visit."""
    return os.path.basename(path)[:13]


def exposure_displacement(path, n=7):
    """Where align moved one exposure: ``(ra, dec, ra_new, dec_new)`` in deg on
    an ``n x n`` grid of its pixels, or ``None`` if the exposure carries no
    solution of its own (not aligned, or itself borrowed)."""
    with warnings.catch_warnings():
        warnings.simplefilter('ignore')
        from jwst.datamodels import ImageModel
    with fits.open(path, memmap=False) as hdul:
        value = str(hdul[0].header.get('CFP_ALGN', ''))
        if (not value or value == NOT_ALIGNED_SENTINEL
                or value.startswith(BORROWED_PREFIX)
                or ALGN_BAK_EXTNAME not in hdul):
            return None
        original = _deserialize_gwcs_from_hdu(hdul[ALGN_BAK_EXTNAME])
    with ImageModel(path) as model:
        x, y = tiemap._grid(model.data.shape, n)
        ra1, dec1 = model.meta.wcs(x, y)
    ra0, dec0 = original(x, y)
    ok = (np.isfinite(ra0) & np.isfinite(dec0)
          & np.isfinite(ra1) & np.isfinite(dec1))
    return ra0[ok], dec0[ok], ra1[ok], dec1[ok]


def fit_visit_map(displacements, outlier_mas=50.0):
    """The linear map of one visit from its exposures' displacements.

    *displacements* is ``[(ra, dec, ra_new, dec_new), ...]``, one per
    exposure. Returns ``(map, stats)``: the map as ``tiemap`` carries one, and
    ``n_exposures``, ``n_rejected`` (exposures more than *outlier_mas* from
    the visit's median shift) and ``rms_mas`` (of the fit, over the exposures
    kept).
    """
    ra_all = np.concatenate([d[0] for d in displacements])
    dec_all = np.concatenate([d[1] for d in displacements])
    ra0, dec0 = float(np.mean(ra_all)), float(np.mean(dec_all))
    proj = []
    for ra, dec, ra1, dec1 in displacements:
        x, y = _project(ra, dec, ra0, dec0)
        x1, y1 = _project(ra1, dec1, ra0, dec0)
        proj.append((x, y, x1 - x, y1 - y))
    shifts = np.array([[np.mean(p[2]), np.mean(p[3])] for p in proj])
    centre = np.median(shifts, axis=0)
    keep = np.hypot(*(shifts - centre).T) <= float(outlier_mas)
    if not keep.any():
        keep[:] = True
    x = np.concatenate([p[0] for p, k in zip(proj, keep) if k])
    y = np.concatenate([p[1] for p, k in zip(proj, keep) if k])
    dx = np.concatenate([p[2] for p, k in zip(proj, keep) if k])
    dy = np.concatenate([p[3] for p, k in zip(proj, keep) if k])
    xc, yc = float(np.mean(x)), float(np.mean(y))
    design = np.column_stack([np.ones_like(x), (x - xc) / 6.0e4,
                              (y - yc) / 6.0e4])
    cx, *_ = np.linalg.lstsq(design, dx, rcond=None)
    cy, *_ = np.linalg.lstsq(design, dy, rcond=None)
    rms = float(np.sqrt(np.mean((design @ cx - dx) ** 2
                                + (design @ cy - dy) ** 2)))
    from campfire_pipeline.imaging.align.tie import _deproject
    rac, decc = _deproject(np.array([xc]), np.array([yc]), ra0, dec0)
    m = dict(ra0=ra0, dec0=dec0, rac=float(rac[0]), decc=float(decc[0]),
             dx=float(cx[0]), dy=float(cy[0]),
             xx=float(cx[1]), xy=float(cx[2]),
             yx=float(cy[1]), yy=float(cy[2]))
    return m, dict(n_exposures=int(keep.sum()),
                   n_rejected=int((~keep).sum()), rms_mas=rms)


def donor_visit_maps(donor_paths, outlier_mas=50.0):
    """``{visit: (map, stats)}`` for the visits the donor has solved."""
    by_visit = {}
    for path in donor_paths:
        d = exposure_displacement(path)
        if d is not None and len(d[0]) >= 6:
            by_visit.setdefault(visit_of(path), []).append(d)
    return {v: fit_visit_map(ds, outlier_mas) for v, ds in by_visit.items()}


def map_hash(m):
    """Short hash of a map, to the precision that matters (0.01 mas)."""
    token = json.dumps({k: round(float(m[k]), 9 if k in ('ra0', 'dec0', 'rac',
                                                         'decc') else 4)
                        for k in tiemap.MAP_KEYS}, sort_keys=True)
    return hashlib.sha256(token.encode()).hexdigest()[:8]


def borrowed_value(donor, m):
    return f'{BORROWED_PREFIX}{donor} m={map_hash(m)}'


def apply_borrowed(path, m, donor, overwrite=False):
    """Give *path* the visit map *m* of *donor*, on top of its original WCS.
    Returns ``'applied'`` or ``'unchanged'``."""
    with warnings.catch_warnings():
        warnings.simplefilter('ignore')
        from jwst.datamodels import ImageModel
        from jwst.assign_wcs.util import update_fits_wcsinfo

    value = borrowed_value(donor, m)
    with fits.open(path, memmap=False) as hdul:
        current = str(hdul[0].header.get('CFP_ALGN', ''))
        original = (_deserialize_gwcs_from_hdu(hdul[ALGN_BAK_EXTNAME])
                    if ALGN_BAK_EXTNAME in hdul else None)
    if current == value and not overwrite:
        return 'unchanged'
    with ImageModel(path) as model:
        if original is None:
            original = model.meta.wcs
        new_wcs = tiemap.corrected_wcs(original, tiemap.wcsinfo_of(model), m,
                                       model.data.shape)
    # Every diagnostic describes one solve; this one measured nothing itself.
    updates = {key: (ALGN_UNDEF, comment)
               for key, comment in ALGN_DIAG_COMMENTS.items()}
    updates['ALGNTIED'] = (False, ALGN_DIAG_COMMENTS['ALGNTIED'])
    updates['ALGNSTAL'] = (True, ALGN_DIAG_COMMENTS['ALGNSTAL'])
    _write_solution(path, new_wcs, value, ImageModel, update_fits_wcsinfo,
                    diag_updates=updates)
    return 'applied'


def _apply_worker(path, m, donor, overwrite):
    """``dispatch`` worker."""
    return apply_borrowed(path, m, donor, overwrite=overwrite)


def run_borrow(borrower_paths, donor_paths, borrower, donor, *,
               outlier_mas=50.0, n_processes=1, overwrite=False):
    """Align the *borrower* filter's exposures with the *donor* filter's visit
    maps. Returns ``{'applied': n, 'unchanged': n, 'not_aligned': n}``."""
    from campfire_pipeline.common.parallel import dispatch

    maps = donor_visit_maps(donor_paths, outlier_mas)
    if not maps:
        raise RuntimeError(
            f"align[{borrower}]: the donor filter {donor} has no aligned "
            f"exposures; align it first.")
    for visit in sorted(maps):
        m, st = maps[visit]
        log(f"align[{borrower}]: {visit} from {donor}: shift "
            f"({m['dx']:+.1f}, {m['dy']:+.1f}) mas, {st['n_exposures']} "
            f"exposure(s), fit rms {st['rms_mas']:.1f} mas"
            + (f", {st['n_rejected']} left out" if st['n_rejected'] else ''))

    tasks, missing = [], []
    for path in borrower_paths:
        if visit_of(path) in maps:
            tasks.append((path, maps[visit_of(path)][0], donor, overwrite))
        else:
            missing.append(path)
    done = dispatch(_apply_worker, tasks, n_processes=n_processes,
                    use_starmap=True) if tasks else []
    for path in missing:
        _stamp_algn(path, NOT_ALIGNED_SENTINEL)
    counts = dict(applied=sum(d == 'applied' for d in done),
                  unchanged=sum(d == 'unchanged' for d in done),
                  not_aligned=len(missing))
    log(f"align[{borrower}]: borrowed from {donor}: {counts['applied']} "
        f"exposure(s) written, {counts['unchanged']} unchanged")
    if missing:
        visits = sorted({visit_of(p) for p in missing})
        log(f"align[{borrower}]: {len(missing)} exposure(s) in "
            f"{len(visits)} visit(s) the donor {donor} has no solution for "
            f"are NOT_ALIGNED: {', '.join(visits)}")
    return counts
