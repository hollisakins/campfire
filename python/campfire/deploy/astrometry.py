"""
Astrometric correction for MSA shutter positions.

The pipeline's shutter positions are in the frame of the catalog the MSA was
planned with. The portal draws the shutters over the field's NIRCam mosaics, so
the deploy moves them into the mosaics' frame: that of the catalog NIRCam is
aligned to, which ``[<field>.nircam.align]`` in fields.toml names
(:func:`campfire.deploy.nircam.align_catalog`). A field with no such catalog has
no mosaics to match, and its shutters keep the raw positions.

The other input is the planning catalog, ``<obs>_msacat.csv`` in the
observation's products directory. Nothing makes this file: it is exported by hand
from the program's MSA source catalog in APT, as a CSV with ``RA`` and ``DEC``
columns in degrees, whose first row under the header is not a source. The
catalog rather than the observed sources, because it has many more objects to
fit with.

The workflow:
  1. Keep the planning catalog's sources within 1.5' of the observed shutters
  2. Match them to the align catalog within 0.3"
  3. Fit a 2nd-order 2D polynomial to the (dRA, dDec) offsets
  4. Evaluate the polynomial at each shutter position

When a field has a catalog but the correction cannot be made (a file is not on
this machine, too few matches), the deploy keeps the positions the database
already has: raw ones would undo an earlier deploy's correction.
"""

from dataclasses import dataclass
from pathlib import Path

import numpy as np
from astropy.coordinates import SkyCoord
from astropy.table import Table
import astropy.units as u

MATCH_RADIUS = 0.3 * u.arcsec
MIN_MATCHES = 6          # the terms of the polynomial
MAX_CORRECTION = 8e-5    # degrees (0.29"); a larger one is not applied

# RA / Dec column names of an align catalog (the pipeline's imaging/refcat/io.py
# accepts the same).
_RADEC_COLUMNS = (('RA', 'DEC'), ('ra', 'dec'), ('RAJ2000', 'DEJ2000'),
                  ('RAJ2000', 'DECJ2000'), ('ALPHA_J2000', 'DELTA_J2000'),
                  ('alpha_j2000', 'delta_j2000'), ('raMean', 'decMean'))


class NoCorrection(Exception):
    """The field has an align catalog, but no correction can be made with it."""


@dataclass(frozen=True)
class ShutterPositions:
    """How an observation's shutter positions were settled."""

    note: str            # in words, for the deploy's output
    failure: str = ''    # why a correction the field should have was not made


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


def _load_align_catalog(path: Path) -> SkyCoord:
    """Positions of the catalog the field's NIRCam mosaics are aligned to."""
    if not path.exists():
        raise NoCorrection(f"align catalog {path.name} is not on this machine")
    try:
        cat = Table.read(path, format='ascii.ecsv')
    except ValueError as e:
        raise NoCorrection(f"could not read align catalog {path.name}: {e}") from e
    for ra, dec in _RADEC_COLUMNS:
        if ra in cat.colnames and dec in cat.colnames:
            radec = np.array([cat[ra], cat[dec]], float)
            radec = radec[:, np.isfinite(radec).all(axis=0)]
            if not radec.size:
                raise NoCorrection(f"align catalog {path.name} is empty")
            return SkyCoord(*radec, unit='deg')
    raise NoCorrection(f"align catalog {path.name} has no RA/Dec columns")


def _fit_correction(msa_coords, ref_coords):
    """Fit a 2D polynomial to the offsets of the matched sources.

    Returns ``(correction, n_matches)``; ``correction(ra, dec)`` gives the
    ``(dRA, dDec)`` of each position, all in degrees of coordinate.
    """
    idx, d2d, _ = msa_coords.match_to_catalog_sky(ref_coords)
    good = d2d < MATCH_RADIUS

    n_matches = int(good.sum())
    if n_matches < MIN_MATCHES:
        raise NoCorrection(f"only {n_matches} of {len(msa_coords)} planning sources "
                           "match the align catalog")

    ra, dec = msa_coords.ra.deg[good], msa_coords.dec.deg[good]
    offsets = np.column_stack([ref_coords.ra.deg[idx[good]] - ra,
                               ref_coords.dec.deg[idx[good]] - dec])
    # Coordinates from the middle of the matches: over a few arcminutes the terms
    # of RA = 215 itself are so nearly proportional that rounding moved the
    # solution by tens of mas.
    ra0, dec0 = ra.mean(), dec.mean()
    params, *_ = np.linalg.lstsq(_terms(ra - ra0, dec - dec0), offsets, rcond=None)

    def correction(r, d):
        return _terms(r - ra0, d - dec0) @ params

    return correction, n_matches


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def correct_shutter_positions(shutters_data, msacat_path, catalog_path):
    """Move shutter ``ra`` / ``dec`` into the align catalog's frame, in place.

    Returns ``(n_corrected, n_matches)``: the records moved, and the matched
    sources the fit rests on. Raises :class:`NoCorrection`, with the records
    untouched, when there is nothing to fit.
    """
    msa_coords = _load_msa_catalog(Path(msacat_path))
    ref_coords = _load_align_catalog(Path(catalog_path))

    # Only the planning sources near the observed shutters: the catalog covers
    # the whole program, and a fit to distant sources says nothing here.
    ra = np.array([r['ra'] for r in shutters_data])
    dec = np.array([r['dec'] for r in shutters_data])
    _, d2d, _ = msa_coords.match_to_catalog_sky(SkyCoord(ra, dec, unit='deg'))
    msa_coords = msa_coords[d2d < 1.5 * u.arcmin]
    if len(msa_coords) < MIN_MATCHES:
        raise NoCorrection(f"only {len(msa_coords)} planning sources near the shutters")

    correction, n_matches = _fit_correction(msa_coords, ref_coords)

    n_corrected = 0
    for rec, (dra, ddec) in zip(shutters_data, correction(ra, dec).tolist()):
        if abs(dra) > MAX_CORRECTION or abs(ddec) > MAX_CORRECTION:
            continue
        rec['ra'] += dra
        rec['dec'] += ddec
        n_corrected += 1
    if not n_corrected:
        raise NoCorrection("the fitted offsets are too large to be real")
    return n_corrected, n_matches


def settle_shutter_positions(shutters_data, obs_dir, obs_name, field, *,
                             skip=False) -> ShutterPositions:
    """Correct an observation's shutter positions in place, if its field has a
    NIRCam align catalog, and say what was done.

    ``failure`` is set when the field has one but the positions could not be
    corrected: the caller then keeps what the database holds.
    """
    if skip:
        return ShutterPositions('raw MSA positions (--skip-astrometry)')
    if not any(r.get('aperture_name', 'MSA') == 'MSA' for r in shutters_data):
        # Fixed slits and IFU apertures: planned without an MSA catalog.
        return ShutterPositions('positions as reduced (no MSA shutters)')

    if not field:
        return ShutterPositions('', failure=f"observations.toml has no field for {obs_name}")

    from campfire.deploy.nircam import align_catalog
    try:
        catalog = align_catalog(field)
    except (RuntimeError, ValueError) as e:     # no $CAMPFIRE_ROOT, or an unreadable file
        return ShutterPositions('', failure=f"could not read fields.toml: {e}")
    if catalog is None:
        return ShutterPositions(f"raw MSA positions (no NIRCam align catalog for {field})")
    try:
        n_corrected, n_matches = correct_shutter_positions(
            shutters_data, Path(obs_dir) / f'{obs_name}_msacat.csv', catalog)
    except NoCorrection as e:
        return ShutterPositions('', failure=str(e))
    left = len(shutters_data) - n_corrected
    return ShutterPositions(
        f"positions corrected to {catalog.name} ({n_matches:,} matches)"
        + (f", {left:,} left raw" if left else ''))
