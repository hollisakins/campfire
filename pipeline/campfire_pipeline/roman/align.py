"""A Roman exposure's fit to the catalog's stars: the field's align phase.

Each detector of each exposure is fitted on its own to the stars of the
field's catalog (Gaia), moved to the exposure's epoch. The fit needs nothing
from any other exposure, so it is the same whichever exposures a run holds,
and one exposure more changes no other's.

Why per detector. On Level 2 files (NEP F158, 49 detectors of 8 visits,
2026-12) a detector sits 1.3 to 10 mas from Gaia, by an offset that is fixed
in the detector's frame: the same detector repeats to about 1 mas from visit
to visit, while the eighteen differ by 4.7 and 3.5 mas rms. A fit per
detector takes that out (detectors of different visits then agree to 1.2 mas
on bright stars; a map per visit leaves 5). Why not the tie between visits
(``roman/tie.py``, ``method = "tie"``): it is solved from every source above
its S/N limit, and faint and extended sources give offsets between two
detectors that differ from the stars' by 3 to 5 mas; it brings those sources
together and leaves the stars 3 mas apart.

What is fitted. Detections above ``snr_min`` whose core holds no saturated or
unusable pixel (``steps/detect.py``, the ``sat`` column: those centroid to
3.1-3.7 mas per axis against Gaia at every magnitude, the others to 5-46),
matched to the catalog at the exposure's epoch. The match first finds the
offset most pairs within ``search_radius`` share, so a Level 2 WCS that is
wrong by less than that is found and corrected. The map is linear in the
tangent plane about the detector (``nircam/align/tiemap.py``): a shift and a
2 x 2 matrix with ``min_general`` stars or more, a shift alone down to
``min_shift``.

An exposure that cannot be fitted (no detections, too few stars, or a fit
scattering by more than ``max_rms``) keeps its Level 2 WCS: it gets the
identity map, ``method = "level2"`` in the table, and a warning at align and
at every combine. An exposure whose Level 2 WCS was more than
``warn_offset`` from the catalog is corrected and reported.

The catalog is the field's (``roman/refcat.py``; ``cfpipe romanwfi refcat``
makes it from Gaia), never fetched here: align needs no network.

The fit reads an exposure's detections file (``roman/sources.py``), not the
exposure, so a field is aligned whether or not its exposures are still on
scratch.

The result is one row per exposure in the field's map table
(``tie.maps_path``), which the combine applies through the field's flag
files. A row is kept while its exposure's detections, the catalog and the
settings are unchanged. Only ``cfpipe romanwfi align`` writes the table; a
job that combines a part of a field takes its maps from :func:`maps_for`,
which writes nothing, so jobs running at once cannot spoil it (it may move
a table an earlier version kept elsewhere into place, unchanged:
``tie.maps_path``).
"""

import hashlib
import json
import os

import numpy as np
from astropy.table import Table

from campfire_pipeline.common.io import log
from campfire_pipeline.roman.tie import MAP_KEYS, _identity, align_dir, maps_path

DEFAULTS = dict(
    snr_min=30.0,          # detections used
    search_radius=1.0,     # arcsec: how wrong a Level 2 WCS may be and be found
    match_radius=0.1,      # arcsec: detection to star, once the offset is known
    min_general=20,        # stars for a shift and a matrix
    min_shift=5,           # stars for a shift alone
    max_rms=12.0,          # mas per axis: a fit scattering more is not used
    warn_offset=20.0,      # mas: a Level 2 WCS further than this is reported
    clip=3.0,              # sigma, iterated
)
#: Bump when the fit gives another map from the same inputs.
_VERSION = 2
_MAS = 3.6e6
_BIN = 40.0               # mas, the offset search's histogram
STAT_KEYS = ('method', 'n_stars', 'rms_mas', 'off_x_mas', 'off_y_mas', 'note')

_CATALOGS = {}


def _catalog(path):
    """The catalog at *path*, read once per process."""
    if path not in _CATALOGS:
        from campfire_pipeline.imaging.refcat.io import read_refcat
        cat = read_refcat(path)
        ra = np.radians(np.asarray(cat['RA'], float))
        dec = np.radians(np.asarray(cat['DEC'], float))
        unit = np.c_[np.cos(dec) * np.cos(ra), np.cos(dec) * np.sin(ra),
                     np.sin(dec)]
        _CATALOGS.clear()
        _CATALOGS[path] = (cat, unit)
    return _CATALOGS[path]


def read_detections(path, snr_min):
    """The detections the fit may use, from a detections file or a canonical
    exposure, or a string saying why there are none."""
    from astropy.io import fits
    with fits.open(path, memmap=False) as h:
        if 'ALGNCAT' not in h:
            return 'no detections'
        hdr = h[0].header
        c = h['ALGNCAT'].data
        if 'sat' not in c.names:
            return 'detections without the core flag'
        ra, dec = np.asarray(c['ra'], float), np.asarray(c['dec'], float)
        keep = ((np.asarray(c['snr'], float) >= snr_min)
                & ~np.asarray(c['sat'], bool)
                & np.isfinite(ra) & np.isfinite(dec))
        mjd = None
        for card in ('EXPMID', 'MJD-AVG'):
            if hdr.get(card) is not None:
                mjd = float(hdr[card])
                break
        if mjd is None and hdr.get('EXPSTART') is not None \
                and hdr.get('EXPEND') is not None:
            mjd = 0.5 * (float(hdr['EXPSTART']) + float(hdr['EXPEND']))
    if mjd is None:
        return 'no exposure time in the header'
    if not keep.any():
        return 'no detections'
    return dict(ra=ra[keep], dec=dec[keep], mjd=mjd)


def _mean_direction(ra, dec):
    """The middle of positions (deg), also across RA = 0."""
    a, d = np.radians(ra), np.radians(dec)
    v = np.array([np.mean(np.cos(d) * np.cos(a)),
                  np.mean(np.cos(d) * np.sin(a)), np.mean(np.sin(d))])
    return (float(np.degrees(np.arctan2(v[1], v[0])) % 360.0),
            float(np.degrees(np.arctan2(v[2], np.hypot(v[0], v[1])))))


def sky_position(path):
    """Where the canonical exposure at *path* is on the sky (deg): the middle
    of its detections, else its header's position.

    A map with no correction still has a tangent point, and the map is only
    the identity on that point's side of the sky (the projection folds the
    far side back), so the point has to be the exposure's.
    """
    from astropy.io import fits
    with fits.open(path, memmap=False) as h:
        if 'ALGNCAT' in h and h['ALGNCAT'].data is not None:
            c = h['ALGNCAT'].data
            ra, dec = np.asarray(c['ra'], float), np.asarray(c['dec'], float)
            ok = np.isfinite(ra) & np.isfinite(dec)
            if ok.any():
                return _mean_direction(ra[ok], dec[ok])
        headers = [h['SCI'].header] if 'SCI' in h else []
        headers.append(h[0].header)
        for hdr in headers:
            for a, d in (('CRVAL1', 'CRVAL2'), ('RA_REF', 'DEC_REF')):
                if hdr.get(a) is not None and hdr.get(d) is not None:
                    return float(hdr[a]) % 360.0, float(hdr[d])
    raise RuntimeError(f'{os.path.basename(path)} has neither detections nor '
                       f'a position in its header')


def identity_map(ra0, dec0):
    """The map that leaves positions near ``(ra0, dec0)`` where they are."""
    m = dict.fromkeys(MAP_KEYS, 0.0)
    m.update(ra0=float(ra0), dec0=float(dec0), rac=float(ra0), decc=float(dec0))
    return m


def _level2(note, ra0, dec0, n=0, rms=np.nan, off=(np.nan, np.nan)):
    return dict(identity_map(ra0, dec0), method='level2', n_stars=int(n),
                rms_mas=float(rms), off_x_mas=float(off[0]),
                off_y_mas=float(off[1]), note=note)


def fit_detector(ra, dec, star_ra, star_dec, config=None):
    """Fit one detector's detections to the stars at its epoch.

    ``ra, dec`` are the detections under the Level 2 WCS, ``star_ra,
    star_dec`` the catalog's stars at the exposure's epoch (degrees). Returns
    a dict: the map (``MAP_KEYS``) and ``STAT_KEYS``. ``off_x_mas`` /
    ``off_y_mas`` are where the stars are from the Level 2 positions (east,
    north), before any fit.
    """
    from scipy.ndimage import uniform_filter
    from scipy.spatial import cKDTree
    from campfire_pipeline.imaging.align.tie import _project

    cfg = {**DEFAULTS, **(config or {})}
    ra, dec = np.asarray(ra, float), np.asarray(dec, float)
    if not len(ra):
        raise ValueError('no detections to fit')
    ra0, dec0 = _mean_direction(ra, dec)       # the tangent point
    det = np.c_[_project(ra, dec, ra0, dec0)]
    if not len(star_ra):
        return _level2('no catalog stars on the detector', ra0, dec0)
    star = np.c_[_project(np.asarray(star_ra, float),
                          np.asarray(star_dec, float), ra0, dec0)]

    # the offset most pairs share
    reach = float(cfg['search_radius']) * 1e3
    tree = cKDTree(det)
    pairs = tree.query_ball_point(star, reach)
    offs = np.array([star[i] - det[j] for i, js in enumerate(pairs) for j in js])
    if len(offs) < int(cfg['min_shift']):
        return _level2(f'{len(offs)} star(s) within {cfg["search_radius"]:g} '
                       f'arcsec of a detection', ra0, dec0, n=len(offs))
    nb = max(int(np.ceil(reach / _BIN)), 2)
    edges = np.linspace(-nb * _BIN, nb * _BIN, 2 * nb + 1)
    hist, _, _ = np.histogram2d(offs[:, 0], offs[:, 1], bins=(edges, edges))
    smooth = uniform_filter(hist, size=3, mode='constant')
    ix, iy = np.unravel_index(np.argmax(smooth), smooth.shape)
    peak = np.array([edges[ix] + _BIN / 2, edges[iy] + _BIN / 2])
    near = np.hypot(*(offs - peak).T) < 2.5 * _BIN
    coarse = np.median(offs[near], axis=0)

    # one detection per star, one star per detection
    dist, j = tree.query(star - coarse)
    ok = dist < float(cfg['match_radius']) * 1e3
    _, first, counts = np.unique(j[ok], return_index=True, return_counts=True)
    idx = np.nonzero(ok)[0][first[counts == 1]]
    p, r = det[j[idx]], star[idx] - det[j[idx]]          # mas; star - detection
    n = len(p)
    if n < int(cfg['min_shift']):
        return _level2(f'{n} star(s) matched', ra0, dec0, n=n)
    off = np.median(r, axis=0)

    def solve(general):
        keep = np.ones(n, bool)
        for _ in range(6):
            if general:
                A = np.c_[np.ones(keep.sum()), p[keep] / 6.0e4]
                coef = np.linalg.lstsq(A, r[keep], rcond=None)[0]   # (3, 2)
            else:
                coef = np.vstack([r[keep].mean(axis=0), np.zeros((2, 2))])
            res = r - (coef[0] + (p / 6.0e4) @ coef[1:])
            mid = np.median(res[keep], axis=0)
            sig = 1.4826 * np.median(np.abs(res[keep] - mid), axis=0)
            new = (np.abs(res - mid) < float(cfg['clip'])
                   * np.maximum(sig, 1.0)).all(axis=1)
            if new.sum() < int(cfg['min_shift']) or (new == keep).all():
                break
            keep = new
        rms = float(np.sqrt(np.mean(res[keep] ** 2)))
        return coef, int(keep.sum()), rms

    general = n >= int(cfg['min_general'])
    coef, kept, rms = solve(general)
    if general and kept < int(cfg['min_general']):
        general = False
        coef, kept, rms = solve(False)
    if rms > float(cfg['max_rms']):
        return _level2(f'the fit scatters by {rms:.1f} mas per axis '
                       f'({kept} stars)', ra0, dec0, n=kept, rms=rms, off=off)
    out = dict(ra0=ra0, dec0=dec0, rac=ra0, decc=dec0,
               dx=float(coef[0, 0]), dy=float(coef[0, 1]),
               xx=float(coef[1, 0]), xy=float(coef[2, 0]),
               yx=float(coef[1, 1]), yy=float(coef[2, 1]))
    out.update(method='general' if general else 'shift', n_stars=kept,
               rms_mas=rms, off_x_mas=float(off[0]), off_y_mas=float(off[1]),
               note='')
    return out


def fit_exposure(path, refcat_path, config=None):
    """:func:`fit_detector` for the exposure whose detections file (or
    canonical exposure) is at *path*."""
    from campfire_pipeline.imaging.refcat.motion import propagate_to_epoch
    cfg = {**DEFAULTS, **(config or {})}
    det = read_detections(path, float(cfg['snr_min']))
    if isinstance(det, str):
        return _level2(det, *sky_position(path))
    cat, unit = _catalog(refcat_path)
    a, d = np.radians(det['ra']), np.radians(det['dec'])
    v = np.c_[np.cos(d) * np.cos(a), np.cos(d) * np.sin(a), np.sin(d)]
    centre = v.mean(axis=0)
    centre /= np.linalg.norm(centre)
    # the stars that can be on the detector: within its detections' reach,
    # the search radius, and a proper motion of an arcsecond a year for 30
    reach = np.arccos(np.clip(v @ centre, -1, 1)).max() \
        + np.radians((float(cfg['search_radius']) + 30.0) / 3600.0)
    near = (unit @ centre) > np.cos(reach)
    stars = propagate_to_epoch(cat[near], det['mjd'])
    return fit_detector(det['ra'], det['dec'], np.asarray(stars['RA'], float),
                        np.asarray(stars['DEC'], float), cfg)


def _key(path, refcat_hash, cfg):
    """What a fit depends on: the exposure's detections (``SRCID`` of its
    detections file, so an exposure made again unchanged keeps its fit), the
    catalog and the settings."""
    from campfire_pipeline.roman import sources
    src = sources.identity(path)
    exposure = (f'{sources.exposure_name(path)}:{src}' if src
                else _identity(path))
    token = json.dumps({'exposure': exposure, 'refcat': refcat_hash,
                        'config': {k: cfg[k] for k in sorted(cfg)},
                        'version': _VERSION}, sort_keys=True, default=str)
    return hashlib.sha256(token.encode()).hexdigest()[:16]


def _refcat_hash(path):
    from campfire_pipeline.imaging import orchestrate as _shared
    return _shared.refcat_hash(path)


def _fit_worker(path, refcat_path, cfg):
    return fit_exposure(path, refcat_path, cfg)


def read_table(field, filtname):
    """The field's map table for *filtname*, or ``None``."""
    path = maps_path(field, filtname)
    if not os.path.exists(path):
        return None
    try:
        return Table.read(path, format='ascii.ecsv')
    except Exception:  # noqa: BLE001 — an unreadable table means fit again
        return None


def on_level2(field, filtname):
    """``{exposure basename: why}`` for the exposures of the field's map
    table that kept their Level 2 WCS."""
    table = read_table(field, filtname)
    if table is None or 'method' not in table.colnames:
        return {}
    return {str(r['name']): str(r['note']) for r in table
            if str(r['method']) == 'level2'}


def warn_level2(field, filtname, where, names=None):
    """Say, loudly, which exposures are on their Level 2 WCS."""
    bad = on_level2(field, filtname)
    if names is not None:
        bad = {n: w for n, w in bad.items() if n in names}
    if not bad:
        return 0
    bar = '!' * 72
    log(bar)
    log(f"WARNING {where}[{filtname}]: {len(bad)} exposure(s) could not be "
        f"fitted to the catalog and are on their LEVEL 2 WCS, unchecked:")
    for name, why in sorted(bad.items())[:30]:
        log(f"WARNING   {name}: {why}")
    if len(bad) > 30:
        log(f"WARNING   ... and {len(bad) - 30} more "
            f"({os.path.basename(maps_path(field, filtname))})")
    log(bar)
    return len(bad)


def _rows(field, cfg, filtname, refcat_path, paths, n_processes=1,
          force=False):
    """The fit of each exposure in *paths* (``{name: detections file}``):
    the field's table row where its key still holds, else a new fit.
    Returns ``({name: row}, {name: key}, how many were fitted)``."""
    from campfire_pipeline.common.parallel import dispatch

    refcat_hash = _refcat_hash(refcat_path)
    keys = {n: _key(p, refcat_hash, cfg) for n, p in paths.items()}
    previous = {}
    table = None if force else read_table(field, filtname)
    if table is not None and 'key' in table.colnames:
        # an empty note is read back masked
        previous = {str(r['key']): {c: ('' if np.ma.is_masked(r[c]) else r[c])
                                    for c in table.colnames}
                    for r in table}
    todo = [n for n in paths if keys[n] not in previous]
    fits_ = dispatch(_fit_worker, [(paths[n], refcat_path, cfg) for n in todo],
                     n_processes=n_processes, use_starmap=True)
    new = dict(zip(todo, fits_))
    rows = {n: (new[n] if n in new else previous[keys[n]]) for n in paths}
    return rows, keys, len(todo)


def maps_for(field, align_cfg, filtname, names, refcat_path, n_processes=1):
    """The maps of the exposures *names* of the field, without writing
    anything: the field's table rows that still hold, and a fit for the
    others. Returns ``({name: map}, {name: why})``, the second for the
    exposures that keep their Level 2 WCS.

    A fit depends on its own exposure alone, so a job that combines a part
    of a field gets the maps the field's align would give it, and jobs that
    run at once share no file they write. ``cfpipe romanwfi align`` is what
    writes the field's table.
    """
    from campfire_pipeline.roman import sources

    cfg = {**DEFAULTS, **(align_cfg.get('detector') or {})}
    found, _ = sources.of_field(field, filtname)
    paths = {n: found[n] for n in names if n in found}
    rows, _, n_new = _rows(field, cfg, filtname, refcat_path, paths,
                           n_processes)
    log(f"align[{filtname}]: maps for {len(paths)} exposure(s), "
        f"{n_new} fitted here")
    return {n: {k: float(r[k]) for k in MAP_KEYS} for n, r in rows.items()}, {
        n: str(r['note']) for n, r in rows.items()
        if str(r['method']) == 'level2'}


def align_filter(field, align_cfg, filtname, refcat_path, n_processes=1,
                 force=False):
    """Fit every exposure of *filtname* to the catalog and write the field's
    map table. Returns the table.

    The exposures are the field's Level 2 files that have detections
    (``roman/sources.py``): the canonical exposures need not be on disk.
    """
    from campfire_pipeline.roman import sources

    cfg = {**DEFAULTS, **(align_cfg.get('detector') or {})}
    paths, missing = sources.of_field(field, filtname)
    if missing:
        log(f"align[{filtname}]: {missing} Level 2 file(s) are not "
            f"processed yet and are left out (run `cfpipe romanwfi process "
            f"--field {field.name}`)")
    if not paths:
        log(f"align[{filtname}]: no exposures")
        return None
    rows_by, keys, n_new = _rows(field, cfg, filtname, refcat_path, paths,
                                 n_processes, force)
    refcat_hash = _refcat_hash(refcat_path)
    log(f"align[{filtname}]: {n_new} of {len(paths)} exposure(s) fitted "
        f"to {os.path.basename(refcat_path)}")
    columns = ('name',) + MAP_KEYS + STAT_KEYS + ('key',)
    rows = {c: [] for c in columns}
    for p in paths:
        row = rows_by[p]
        rows['name'].append(p)
        rows['key'].append(keys[p])
        for c in MAP_KEYS:
            rows[c].append(float(row[c]))
        for c in STAT_KEYS:
            rows[c].append(row[c])
    out = Table({c: (np.asarray(rows[c], dtype=str)
                     if c in ('name', 'method', 'note', 'key')
                     else np.asarray(rows[c])) for c in columns})
    methods = [str(m) for m in out['method']]
    off = np.hypot(np.asarray(out['off_x_mas'], float),
                   np.asarray(out['off_y_mas'], float))
    fitted = np.array([m != 'level2' for m in methods])
    out.meta.update(
        method='detector', filter=filtname,
        refcat=os.path.basename(refcat_path), refcat_rc=refcat_hash,
        n_exposures=len(out), n_general=methods.count('general'),
        n_shift=methods.count('shift'), n_level2=methods.count('level2'),
        config={k: cfg[k] for k in sorted(cfg)})
    os.makedirs(align_dir(field), exist_ok=True)
    path = maps_path(field, filtname)
    tmp = path + '.tmp'
    out.write(tmp, format='ascii.ecsv', overwrite=True)
    os.replace(tmp, path)
    if fitted.any():
        o = off[fitted]
        log(f"align[{filtname}]: {int(fitted.sum())} exposure(s) fitted "
            f"({methods.count('general')} with a matrix, "
            f"{methods.count('shift')} with a shift alone); the Level 2 WCS "
            f"was {np.median(o):.1f} mas from the catalog (median), "
            f"{np.max(o):.1f} at most; "
            f"{np.median(np.asarray(out['rms_mas'], float)[fitted]):.1f} mas "
            f"per star and axis after the fit")
    far = fitted & (off > float(cfg['warn_offset']))
    if far.any():
        log(f"WARNING align[{filtname}]: the Level 2 WCS of {int(far.sum())} "
            f"exposure(s) was more than {cfg['warn_offset']:g} mas from the "
            f"catalog; they are corrected:")
        for i in np.nonzero(far)[0][:30]:
            log(f"WARNING   {out['name'][i]}: {off[i]:.0f} mas "
                f"({int(out['n_stars'][i])} stars)")
    warn_level2(field, filtname, 'align')
    return out


def run_align(field, config, filters, n_processes=1, overwrite=False):
    """The align phase of a Roman field: per detector (:func:`align_filter`),
    or the tie between visits with ``[romanwfi.align] method = "tie"``."""
    from campfire_pipeline.config import get_nircam_step_config
    from campfire_pipeline.imaging import orchestrate as _shared
    from campfire_pipeline.roman import tie

    align_cfg = get_nircam_step_config('align', config, field)
    method = str(align_cfg.get('method', 'detector')).lower()
    if method not in ('detector', 'tie'):
        raise ValueError(f"[romanwfi.align] method = {method!r}: "
                         f"'detector' or 'tie'")
    from campfire_pipeline.roman import refcat
    refcat_path = refcat.catalog_path(field, align_cfg)
    if not os.path.exists(refcat_path):
        raise FileNotFoundError(
            f"align: field '{field.name}' has no catalog ({refcat_path}). "
            f"Make it with `cfpipe romanwfi refcat --field {field.name}` "
            f"(it queries Gaia, so run it where there is a network "
            f"connection). A Roman field is aligned by default; "
            f"[{field.name}.romanwfi.align] enabled = false uses the Level 2 "
            f"WCS as delivered, unchecked.")
    refcat.check_coverage(field, refcat_path, filters)
    log(f"=== Align phase: field={field.name}, filters={filters}, "
        f"catalog={os.path.basename(refcat_path)}, method={method} ===")
    for filt in filters:
        log(f"--- Align: {filt} ---")
        if method == 'tie':
            tie.tie_filter(field, align_cfg, filt, refcat_path, n_processes,
                           force=overwrite)
        else:
            align_filter(field, align_cfg, filt, refcat_path, n_processes,
                         force=overwrite)
