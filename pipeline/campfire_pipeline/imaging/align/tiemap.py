"""
Applying a visit-tie map to positions and to an exposure's WCS.

``tie.tie_field`` solves one linear map per unit (a visit in a filter)::

    corrected = measured + (dx, dy) + [[xx, xy], [yx, yy]] . offset

in the gnomonic tangent plane about ``(ra0, dec0)``, with ``offset`` the
position relative to the unit's centre ``(rac, decc)`` in arcmin and the result
in mas. A map is carried as a plain dict with those ten numbers
(:func:`unit_maps` builds them from the tie's unit table).

:func:`corrected_wcs` turns a map into a corrected gwcs. It does not compose
transforms by hand: it evaluates the map on a grid of the detector's pixels and
fits the ``tweakwcs`` correction, in the same tangent-plane form ``align`` uses
for every other correction, to those exact positions. The fit is checked
against the map and fails loudly if they disagree.

**A map is always relative to the exposure's per-visit fit** (stage 1 of the
align phase), not to whatever the exposure carries now. The align phase
records the map it applied in the exposure's header (:func:`header_cards`);
the next tie takes the detections back to their pre-tie positions
(:func:`invert_on_sky`), solves from there, and compares the new map with the
recorded one (:func:`difference_mas`). The same inputs therefore give the same
map, and an exposure is rewritten only when its map has really changed. Tying
from the already-tied positions instead does not have that property: each pass
moves every visit by a few tenths of a mas.
"""

import numpy as np

from campfire_pipeline.imaging.align.tie import _deproject, _project

MAP_KEYS = ('ra0', 'dec0', 'rac', 'decc', 'dx', 'dy', 'xx', 'xy', 'yx', 'yy')
# A linear map in the field's tangent plane is not exactly linear in a
# detector's own tangent plane; the difference is far below this.
_FIT_TOLERANCE_MAS = 0.01


def unit_maps(units, detectors=None):
    """``{key: map}`` from the tables of :func:`tie.tie_field`.

    One entry per unit, keyed by the unit. With *detectors* (the tie's
    detector-shift table) also one per (unit, detector), keyed
    ``"<unit>/<detector>"``: the unit's map with the detector's shift added.
    :func:`map_of` picks the one an exposure takes.
    """
    ra0, dec0 = float(units.meta['ra0']), float(units.meta['dec0'])
    maps = {
        str(row['unit']): dict(
            ra0=ra0, dec0=dec0,
            rac=float(row['ra_center']), decc=float(row['dec_center']),
            dx=float(row['dx_mas']), dy=float(row['dy_mas']),
            xx=float(row['xx']), xy=float(row['xy']),
            yx=float(row['yx']), yy=float(row['yy']))
        for row in units
    }
    if detectors is not None:
        for row in detectors:
            base = maps[str(row['unit'])]
            maps[f"{row['unit']}/{row['detector']}"] = dict(
                base, dx=base['dx'] + float(row['dx_mas']),
                dy=base['dy'] + float(row['dy_mas']))
    return maps


def map_of(maps, exposure, by_module=False):
    """The map an exposure (as ``tie.read_exposure`` returns it) takes: its
    detector's where the tie solved one, else its unit's."""
    from campfire_pipeline.imaging.align.tie import detector_key_of, unit_key_of
    m = maps.get(detector_key_of(exposure, by_module))
    return m if m is not None else maps[unit_key_of(exposure, by_module)]


def apply_to_sky(ra, dec, m):
    """Positions (deg) moved by map ``m``; returns ``(ra, dec)`` in deg."""
    x, y = _project(np.asarray(ra, float), np.asarray(dec, float),
                    m['ra0'], m['dec0'])
    xc, yc = _project(np.array([m['rac']]), np.array([m['decc']]),
                      m['ra0'], m['dec0'])
    xp, yp = (x - xc[0]) / 6.0e4, (y - yc[0]) / 6.0e4      # arcmin
    return _deproject(x + m['dx'] + m['xx'] * xp + m['xy'] * yp,
                      y + m['dy'] + m['yx'] * xp + m['yy'] * yp,
                      m['ra0'], m['dec0'])


def invert_on_sky(ra, dec, m):
    """Positions (deg) taken back through map ``m``: the inverse of
    :func:`apply_to_sky`."""
    x, y = _project(np.asarray(ra, float), np.asarray(dec, float),
                    m['ra0'], m['dec0'])
    xc, yc = _project(np.array([m['rac']]), np.array([m['decc']]),
                      m['ra0'], m['dec0'])
    # corrected - c = (I + M/arcmin) (p - c) + d
    a = np.array([[1.0 + m['xx'] / 6.0e4, m['xy'] / 6.0e4],
                  [m['yx'] / 6.0e4, 1.0 + m['yy'] / 6.0e4]])
    inv = np.linalg.inv(a)
    ux, uy = x - xc[0] - m['dx'], y - yc[0] - m['dy']
    return _deproject(xc[0] + inv[0, 0] * ux + inv[0, 1] * uy,
                      yc[0] + inv[1, 0] * ux + inv[1, 1] * uy,
                      m['ra0'], m['dec0'])


def difference_mas(ra, dec, new, old):
    """How far apart maps ``new`` and ``old`` put each (pre-tie) position, in
    mas. ``old=None`` (no map applied yet) is the identity."""
    if old is None:
        return shift_mas(ra, dec, new)
    ra1, dec1 = apply_to_sky(ra, dec, new)
    ra2, dec2 = apply_to_sky(ra, dec, old)
    return np.hypot((ra1 - ra2) * np.cos(np.radians(dec1)), dec1 - dec2) * 3.6e6


# The map an exposure carries, in its primary header (written by
# ``apply.apply_tie_map``; meaningful only while ``ALGNTIED`` is true).
_HEADER_KEYS = dict(ra0='ALGNTRA0', dec0='ALGNTDE0', rac='ALGNTRAC',
                    decc='ALGNTDEC', dx='ALGNTDX', dy='ALGNTDY',
                    xx='ALGNTXX', xy='ALGNTXY', yx='ALGNTYX', yy='ALGNTYY')


def header_cards(m):
    """``{keyword: (value, comment)}`` recording map ``m`` on an exposure."""
    return {key: (float(m[name]), f'align: visit-tie map, {name}')
            for name, key in _HEADER_KEYS.items()}


def map_from_header(header):
    """The visit-tie map an exposure carries, or ``None``."""
    if not bool(header.get('ALGNTIED', False)):
        return None
    try:
        return {name: float(header[key]) for name, key in _HEADER_KEYS.items()}
    except (KeyError, TypeError, ValueError):
        return None


def shift_mas(ra, dec, m):
    """How far map ``m`` moves each position, in mas."""
    x, y = _project(np.asarray(ra, float), np.asarray(dec, float),
                    m['ra0'], m['dec0'])
    xc, yc = _project(np.array([m['rac']]), np.array([m['decc']]),
                      m['ra0'], m['dec0'])
    xp, yp = (x - xc[0]) / 6.0e4, (y - yc[0]) / 6.0e4
    return np.hypot(m['dx'] + m['xx'] * xp + m['xy'] * yp,
                    m['dy'] + m['yx'] * xp + m['yy'] * yp)


def _grid(shape, n=9):
    ny, nx = shape
    gx, gy = np.meshgrid(np.linspace(0, nx - 1, n), np.linspace(0, ny - 1, n))
    return gx.ravel(), gy.ravel()


def corrected_wcs(wcs, wcsinfo, m, shape=(2048, 2048), undo=None):
    """The gwcs ``wcs`` with map ``m`` applied.

    ``undo`` is a map ``wcs`` already carries: it is taken out first, so the
    result is the pre-tie WCS with ``m`` applied (``m`` replaces ``undo``).

    ``wcsinfo`` is ``{'v2_ref', 'v3_ref', 'roll_ref'}`` of the exposure, as
    ``tweakwcs`` needs it. Raises ``RuntimeError`` when the fitted correction
    does not reproduce the map to :data:`_FIT_TOLERANCE_MAS`.
    """
    from astropy.table import Table
    from tweakwcs.imalign import align_wcs

    from campfire_pipeline.imaging.align.solve import make_corrector

    x, y = _grid(shape)
    ra, dec = wcs(x, y)
    ok = np.isfinite(ra) & np.isfinite(dec)
    x, y, ra, dec = x[ok], y[ok], ra[ok], dec[ok]
    if undo is not None:
        ra, dec = invert_on_sky(ra, dec, undo)
    tra, tdec = apply_to_sky(ra, dec, m)
    out, err = wcs, None
    # One fit is exact on a WCS without an earlier correction. On top of a
    # large one (an arcsecond-level per-visit fit) it leaves a few hundredths
    # of a mas, which a second fit to the same targets removes.
    for _ in range(4):
        corr = make_corrector(
            out, dict(wcsinfo),
            meta={'catalog': Table({'x': x, 'y': y}), 'group_id': 'tiemap',
                  'name': 'tiemap'})
        align_wcs([corr], refcat=Table({'RA': tra, 'DEC': tdec}),
                  enforce_user_order=True, expand_refcat=False, minobj=None,
                  match=None, fitgeom='general', nclip=None)
        out = corr.wcs
        ra2, dec2 = out(x, y)
        err = np.hypot((ra2 - tra) * np.cos(np.radians(tdec)), dec2 - tdec) * 3.6e6
        if np.all(np.isfinite(err)) and err.max() < 0.1 * _FIT_TOLERANCE_MAS:
            break
    if not np.all(np.isfinite(err)) or err.max() > _FIT_TOLERANCE_MAS:
        raise RuntimeError(
            f"tie map not reproduced by the WCS correction "
            f"(max {np.nanmax(err):.3g} mas)")
    return out


def wcsinfo_of(model):
    """``{'v2_ref', 'v3_ref', 'roll_ref'}`` from an open datamodel."""
    wi = model.meta.wcsinfo.instance
    return {'v2_ref': wi['v2_ref'], 'v3_ref': wi['v3_ref'],
            'roll_ref': wi['roll_ref']}
