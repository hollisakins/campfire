"""A Roman field's catalog of Gaia stars: what its align phase fits to.

``cfpipe romanwfi refcat --field <field>`` queries Gaia DR4 over the
footprints of the field's Level 2 files and writes the catalog to the field's
astrometric-catalog directory. It is a step of its own, not part of align,
because it needs the network and align does not: on a cluster it runs once
on a login node, and the jobs find the catalog on disk.

The footprints come from the Level 2 disk index, so the catalog can be made
as soon as the files are downloaded. The sky is covered with cones of at most
``MAX_RADIUS`` (one, for a field that fits in one); the catalog records them
(``meta['params']['cones']``), and the step does nothing while they cover
every Level 2 file of the field. Align refuses a catalog made here that does
not cover an exposure, with the command to run; a catalog a field names
itself (``[<field>.romanwfi.align] absolute``) and that was not made here is
not checked.
"""

import os

import numpy as np

from campfire_pipeline.common.io import log

#: Degrees: the largest cone of one query.
MAX_RADIUS = 1.0
#: Degrees a cone reaches beyond the footprints: proper motions, and a
#: Level 2 WCS that is wrong (``[romanwfi.align.detector] search_radius``).
MARGIN = 2.0 / 60.0
DEFAULT_MAG_MAX = 20.5


def default_name(field):
    return f"{field.name}_gaia_dr4.ecsv"


def catalog_path(field, align_cfg):
    """The field's catalog: the one ``[<field>.romanwfi.align]`` names
    (``reference``, else ``absolute``), else :func:`default_name`, in the
    field's astrometric-catalog directory."""
    name = (align_cfg.get('reference') or align_cfg.get('absolute')
            or align_cfg.get('refcat') or default_name(field))
    return os.path.join(field.refcat_dir, name)


def _unit(ra, dec):
    a, d = np.radians(np.asarray(ra, float)), np.radians(np.asarray(dec, float))
    return np.c_[np.cos(d) * np.cos(a), np.cos(d) * np.sin(a), np.sin(d)]


def footprints(field, filters=None):
    """``{Level 2 name: (ra, dec)}``: the corners of the field's Level 2
    files of *filters* (default: all of the field's), from the disk index."""
    by_path = {row['path']: (name, row) for name, row in
               field.l2_index().items()}
    out = {}
    for filt in (filters or field.filters):
        for path in field.get_l2_files(filt):
            name, row = by_path[path]
            parts = str(row['footprint']).split()
            if len(parts) < 8:
                continue
            out[name] = (np.array([float(v) for v in parts[2::2]]),
                         np.array([float(v) for v in parts[3::2]]))
    return out


def cover(corners, max_radius=MAX_RADIUS, margin=MARGIN):
    """Cones ``[(ra, dec, radius)]`` (degrees) that together hold every
    corner in *corners* (an ``(n, 3)`` array of unit vectors), each reaching
    *margin* beyond the corners it is there for."""
    centre = corners.mean(axis=0)
    centre /= np.linalg.norm(centre)
    reach = float(np.degrees(np.arccos(np.clip(corners @ centre, -1, 1)).max()))
    ra0 = float(np.degrees(np.arctan2(centre[1], centre[0])) % 360.0)
    dec0 = float(np.degrees(np.arcsin(centre[2])))
    if reach + margin <= max_radius:
        return [(ra0, dec0, reach + margin)]
    # squares of a tangent plane about the centre, each inside one cone
    east = np.cross([0.0, 0.0, 1.0], centre)
    if np.linalg.norm(east) < 1e-9:                    # at a pole
        east = np.array([1.0, 0.0, 0.0])
    east /= np.linalg.norm(east)
    north = np.cross(centre, east)
    along = corners @ centre
    if along.min() <= 0.2:
        raise ValueError("the field's Level 2 files span too much sky for "
                         "one catalog")
    x, y = corners @ east / along, corners @ north / along      # radians
    side = np.radians(max_radius - margin) * np.sqrt(2.0)
    cells = sorted({(int(i), int(j)) for i, j in
                    zip(np.floor(x / side), np.floor(y / side))})
    cones = []
    for i, j in cells:
        v = centre + (i + 0.5) * side * east + (j + 0.5) * side * north
        v /= np.linalg.norm(v)
        cones.append((float(np.degrees(np.arctan2(v[1], v[0])) % 360.0),
                      float(np.degrees(np.arcsin(v[2]))), float(max_radius)))
    return cones


def uncovered(cones, feet):
    """The names in *feet* (``{name: (ra, dec)}``) with a corner outside
    every cone."""
    if not feet:
        return []
    centres = _unit([c[0] for c in cones], [c[1] for c in cones])
    cosr = np.cos(np.radians([c[2] for c in cones]))
    return sorted(name for name, (ra, dec) in feet.items()
                  if not ((_unit(ra, dec) @ centres.T) >= cosr).any(axis=1).all())


def cones_of(path):
    """The cones a catalog made here covers, or ``None`` for any other
    catalog (or none)."""
    if not os.path.exists(path):
        return None
    from astropy.table import Table
    try:
        meta = Table.read(path, format='ascii.ecsv').meta
    except Exception:  # noqa: BLE001 — not a catalog this module can vouch for
        return None
    cones = (meta.get('params') or {}).get('cones')
    return [tuple(float(v) for v in c) for c in cones] if cones else None


def check_coverage(field, path, filters):
    """Refuse a catalog made here that misses a Level 2 file of *filters*."""
    cones = cones_of(path)
    if cones is None:
        return
    missed = uncovered(cones, footprints(field, filters))
    if missed:
        raise ValueError(
            f"align: the catalog {os.path.basename(path)} does not cover "
            f"{len(missed)} exposure(s) of field '{field.name}' "
            f"(e.g. {missed[0]}). Run `cfpipe romanwfi refcat --field "
            f"{field.name}` where there is a network connection.")


def build(field, align_cfg, filters=None, mag_max=DEFAULT_MAG_MAX,
          overwrite=False, query=None):
    """Query Gaia over the field's Level 2 files and write its catalog.
    Returns the catalog's path. *query* stands in for
    ``imaging.refcat.query.query_gaia`` in tests."""
    from astropy.table import unique, vstack
    from campfire_pipeline.imaging.refcat.io import make_meta, write_refcat

    path = catalog_path(field, align_cfg)
    feet = footprints(field, filters)
    if not feet:
        raise ValueError(f"field '{field.name}' has no Level 2 files on disk "
                         f"to make a catalog for")
    existing = cones_of(path)
    if os.path.exists(path) and not overwrite:
        if existing is None:
            raise ValueError(
                f"{path} exists and was not made by `cfpipe romanwfi "
                f"refcat`; --overwrite replaces it")
        missed = uncovered(existing, feet)
        if not missed:
            log(f"refcat: {os.path.basename(path)} covers the field's "
                f"{len(feet)} Level 2 file(s); nothing to do")
            return path
        log(f"refcat: {os.path.basename(path)} misses {len(missed)} of "
            f"{len(feet)} Level 2 file(s); querying again")
    if query is None:
        from campfire_pipeline.imaging.refcat.query import query_gaia as query
    corners = np.vstack([_unit(ra, dec) for ra, dec in feet.values()])
    cones = cover(corners)
    log(f"refcat: Gaia DR4 over {len(feet)} Level 2 file(s) of "
        f"'{field.name}': {len(cones)} cone(s), G < {mag_max:g}")
    parts = []
    for n, (ra, dec, radius) in enumerate(cones, start=1):
        part = query((ra, dec), radius, mag_band='G', mag_max=mag_max)
        log(f"refcat: cone {n}/{len(cones)} at ({ra:.4f}, {dec:+.4f}), "
            f"{radius:.3f} deg: {len(part)} sources")
        if len(part):
            parts.append(part)
    if not parts:
        raise ValueError("refcat: Gaia returned no sources over the field")
    table = unique(vstack(parts), keys='source_id') if len(parts) > 1 \
        else parts[0]
    table.meta.update(make_meta(field.name, source='query', params={
        'backend': 'gaia', 'mag_band': 'G', 'mag_max': mag_max,
        'cones': [list(c) for c in cones], 'n_level2': len(feet)},
        notes='cfpipe romanwfi refcat'))
    tmp = path + '.tmp'
    write_refcat(table, tmp, overwrite=True)
    os.replace(tmp, path)
    log(f"refcat: {len(table)} sources written to {path}")
    return path
