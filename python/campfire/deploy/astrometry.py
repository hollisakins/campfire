"""
Astrometric correction for MSA shutter positions.

The pipeline's shutter positions are in the frame of the catalog the MSA was
planned with. The portal draws the shutters over the field's NIRCam mosaics, so
the deploy moves them into the mosaics' frame. It takes two catalogs:

* the reference, a catalog in the frame of the mosaics, which the field names in
  fields.toml::

      [uds.nircam]
      shutter_catalog = "<file>"    # in reference/nircam/uds/astrom_cats/

  ECSV or FITS, with RA and Dec in degrees. Sources extracted from the mosaics
  themselves serve, as does the catalog the mosaics are aligned to. It is named
  on its own because the machine that deploys spectra need not have the latter.

* the planning catalog, ``<obs>_msacat.csv`` in the observation's products
  directory. Nothing makes this file: it is exported by hand from the program's
  MSA source catalog in APT, as a CSV with ``RA`` and ``DEC`` columns in degrees,
  whose first row under the header is not a source. The catalog rather than the
  observed sources, because it has many more objects to fit with.

The workflow:
  1. Keep the planning catalog's sources within 1.5' of the observed shutters
  2. Match them to the reference within 0.3"
  3. Fit a 2nd-order 2D polynomial to the (dRA, dDec) offsets
  4. Evaluate the polynomial at each shutter position; for a shutter beyond the
     area of the matches (the reference covers part of the observation), at the
     match nearest to it, since the polynomial says nothing out there

Most observations have neither catalog, and their shutters keep the raw
positions. When one of the two is there but the correction cannot be made (the
other is missing, too few matches), the deploy keeps the positions the database
already has: raw ones would undo an earlier deploy's correction.
"""

from dataclasses import dataclass
from pathlib import Path

import numpy as np
from astropy.coordinates import SkyCoord
from astropy.table import Table
import astropy.units as u
from scipy.spatial import ConvexHull, QhullError, cKDTree

MATCH_RADIUS = 0.3 * u.arcsec
MIN_MATCHES = 6          # the terms of the polynomial
MAX_CORRECTION = 8e-5    # degrees (0.29"); a larger one is not applied

# RA / Dec column names of a reference catalog (the pipeline's
# imaging/refcat/io.py accepts the same).
_RADEC_COLUMNS = (('RA', 'DEC'), ('ra', 'dec'), ('RAJ2000', 'DEJ2000'),
                  ('RAJ2000', 'DECJ2000'), ('ALPHA_J2000', 'DELTA_J2000'),
                  ('alpha_j2000', 'delta_j2000'), ('raMean', 'decMean'))


class NoCorrection(Exception):
    """The observation should be corrected, but cannot be."""


@dataclass(frozen=True)
class ShutterPositions:
    """How an observation's shutter positions were settled."""

    note: str            # in words, for the deploy's output
    failure: str = ''    # why a correction the observation should have was not made


@dataclass(frozen=True)
class Correction:
    """What a correction did."""

    n_corrected: int     # shutter records moved
    n_matches: int       # matched sources the fit rests on
    n_beyond: int        # records beyond the area of the matches


# ---------------------------------------------------------------------------
# Internals
# ---------------------------------------------------------------------------

def _terms(x, y):
    """The terms of a 2nd-order polynomial in x and y, one row per position."""
    return np.column_stack([np.ones_like(x), x, y, x**2, y**2, x * y])


def _load_msa_catalog(path: Path) -> SkyCoord:
    """Positions of the MSA planning catalog exported from APT."""
    if not path.exists():
        raise NoCorrection(f"no {path.name} on this machine")
    try:
        cat = Table.read(path)[1:]  # the first row is not a source
        return SkyCoord(cat['RA'], cat['DEC'], unit='deg')
    except (KeyError, ValueError) as e:
        raise NoCorrection(f"could not read {path.name}: {e}") from e


def _load_reference_catalog(path: Path) -> SkyCoord:
    """Positions of the catalog a field's ``shutter_catalog`` names."""
    if not path.exists():
        raise NoCorrection(f"{path} does not exist")
    try:
        cat = Table.read(path)
    except (OSError, TypeError, ValueError) as e:   # TypeError: a format astropy cannot tell
        raise NoCorrection(f"could not read {path.name}: {e}") from e
    for names in _RADEC_COLUMNS:
        if set(names) <= set(cat.colnames):
            radec = np.array([np.ma.filled(np.ma.array(cat[n], dtype=float), np.nan)
                              for n in names])
            radec = radec[:, np.isfinite(radec).all(axis=0)]
            if not radec.size:
                raise NoCorrection(f"{path.name} is empty")
            return SkyCoord(*radec, unit='deg')
    raise NoCorrection(f"{path.name} has no RA/Dec columns")


def _fit_correction(msa_coords, ref_coords):
    """Fit a 2D polynomial to the offsets of the matched sources.

    Returns ``(correction, n_matches)``; ``correction(ra, dec)`` gives the
    ``(dRA, dDec)`` of each position, in degrees of coordinate, and whether it
    is beyond the area of the matches.
    """
    idx, d2d, _ = msa_coords.match_to_catalog_sky(ref_coords)
    good = d2d < MATCH_RADIUS

    n_matches = int(good.sum())
    if n_matches < MIN_MATCHES:
        raise NoCorrection(f"only {n_matches} of {len(msa_coords)} planning sources "
                           "match the shutter catalog")

    ra, dec = msa_coords.ra.deg[good], msa_coords.dec.deg[good]
    offsets = np.column_stack([ref_coords.ra.deg[idx[good]] - ra,
                               ref_coords.dec.deg[idx[good]] - dec])
    # Coordinates from the middle of the matches: over a few arcminutes the terms
    # of RA = 215 itself are so nearly proportional that rounding moved the
    # solution by tens of mas.
    ra0, dec0 = ra.mean(), dec.mean()

    def plane(r, d):
        return np.column_stack([(r - ra0) * np.cos(np.radians(dec0)), d - dec0])

    matched = plane(ra, dec)
    params, *_ = np.linalg.lstsq(_terms(*matched.T), offsets, rcond=None)
    try:
        edges = ConvexHull(matched).equations
    except QhullError as e:
        raise NoCorrection("the matched sources are all on one line") from e
    tree = cKDTree(matched)

    def correction(r, d):
        xy = plane(r, d)
        beyond = (xy @ edges[:, :2].T + edges[:, 2] > 0).any(axis=1)
        xy[beyond] = matched[tree.query(xy[beyond])[1]]
        return _terms(*xy.T) @ params, beyond

    return correction, n_matches


def _shutter_catalog(field: str) -> Path | None:
    """The catalog a field's ``[<field>.nircam] shutter_catalog`` names, whether
    or not the file is there; None when it names none."""
    from campfire.deploy.fields import instrument_table, load_fields_toml
    from campfire.deploy.nircam import _resolve_nircam_dirs
    name = instrument_table(load_fields_toml().get(field)).get('shutter_catalog')
    return _resolve_nircam_dirs(field)['reference'] / 'astrom_cats' / name if name else None


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def correct_shutter_positions(shutters_data, msacat_path, catalog_path) -> Correction:
    """Move shutter ``ra`` / ``dec`` into the reference catalog's frame, in place.

    Raises :class:`NoCorrection`, with the records untouched, when there is
    nothing to fit.
    """
    msa_coords = _load_msa_catalog(Path(msacat_path))
    ref_coords = _load_reference_catalog(Path(catalog_path))

    # Only the planning sources near the observed shutters: the catalog covers
    # the whole program, and a fit to distant sources says nothing here.
    ra = np.array([r['ra'] for r in shutters_data])
    dec = np.array([r['dec'] for r in shutters_data])
    _, d2d, _ = msa_coords.match_to_catalog_sky(SkyCoord(ra, dec, unit='deg'))
    msa_coords = msa_coords[d2d < 1.5 * u.arcmin]
    if len(msa_coords) < MIN_MATCHES:
        raise NoCorrection(f"only {len(msa_coords)} planning sources near the shutters")

    correction, n_matches = _fit_correction(msa_coords, ref_coords)
    offsets, beyond = correction(ra, dec)
    apply = (np.abs(offsets) <= MAX_CORRECTION).all(axis=1)
    if not apply.any():
        raise NoCorrection("the fitted offsets are too large to be real")
    for i in np.flatnonzero(apply):
        shutters_data[i]['ra'] += float(offsets[i, 0])
        shutters_data[i]['dec'] += float(offsets[i, 1])
    return Correction(int(apply.sum()), n_matches, int((beyond & apply).sum()))


def settle_shutter_positions(shutters_data, obs_dir, obs_name, field, *,
                             skip=False) -> ShutterPositions:
    """Correct an observation's shutter positions in place, if there are catalogs
    to do it with, and say what was done.

    ``failure`` is set when one of the two catalogs is there but the positions
    could not be corrected: the caller then keeps what the database holds.
    """
    if skip:
        return ShutterPositions('raw MSA positions (--skip-astrometry)')
    if not any(r.get('aperture_name', 'MSA') == 'MSA' for r in shutters_data):
        # Fixed slits and IFU apertures: planned without an MSA catalog.
        return ShutterPositions('positions as reduced (no MSA shutters)')

    msacat = Path(obs_dir) / f'{obs_name}_msacat.csv'
    try:
        catalog = _shutter_catalog(field)
    except (RuntimeError, ValueError) as e:     # no $CAMPFIRE_ROOT, or an unreadable file
        return ShutterPositions('', failure=f"could not read fields.toml: {e}")
    if catalog is None:
        if msacat.exists():
            return ShutterPositions('', failure=(
                f"there is a {msacat.name}, but no shutter_catalog in "
                f"[{field or '<field>'}.nircam] of fields.toml"))
        return ShutterPositions('raw MSA positions')
    try:
        done = correct_shutter_positions(shutters_data, msacat, catalog)
    except NoCorrection as e:
        return ShutterPositions('', failure=str(e))
    note = f"positions corrected to {catalog.name} ({done.n_matches:,} matches)"
    if done.n_beyond:
        note += f", {done.n_beyond:,} outside the matched area moved as the nearest match"
    if left := len(shutters_data) - done.n_corrected:
        note += f", {left:,} left raw"
    return ShutterPositions(note)
