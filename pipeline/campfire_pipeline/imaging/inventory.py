"""The inventory: the exposures a field's instrument table selects.

One row per exposure (one detector): where its raw file is, whether the
field's ``files`` and ``skip`` select it, and its footprint on the sky. From
the footprints follows which tiles of a grid the data touch
(:meth:`Inventory.coverage`), for a grid by list, by rule or on the Roman sky
map alike. That is what ``status --by tile`` shows, and what makes the tiles
of a grid by rule exist: a tile the selected data touch is a tile to build.

The inventory is built from what each instrument already keeps, so making it
opens no exposure in the usual case:

- **NIRCam, MIRI** (:func:`jwst_rows`): the ``manifest.ecsv`` the downloader
  writes in each program's raw directory, which holds MAST's ``s_region`` for
  every file. A raw file on disk that no manifest lists (copied in by hand)
  is still a row; its footprint, like that of a file the manifest has no
  ``s_region`` for, is read from its header.
- **Roman WFI**: the Level 2 index (``roman/disk_index.py``), through
  ``RomanField.inventory_rows``.

It is generated and never edited or stored: it is rebuilt, once per run, from
those files (``Field.inventory``).

A footprint here is the archive's, from the pointing and not from the
aligned WCS, good to about an arcsecond. Coverage therefore pads each tile
by ``geometry.DEFAULT_TILE_BUFFER_DEG``: a tile listed here may turn out to
have no exposure once ``resample`` selects with the real WCS, never the
reverse.
"""

import os
from dataclasses import dataclass
from fnmatch import fnmatchcase
from glob import glob
from typing import Optional

import numpy as np

from campfire_pipeline.imaging.geometry import (
    DEFAULT_TILE_BUFFER_DEG, polygon_from_sregion, read_sregion_polygon,
)

MANIFEST_NAME = 'manifest.ecsv'
_INDEX_MAX = 99


@dataclass(frozen=True)
class Exposure:
    """One exposure of one detector. ``path`` is its raw file, or ``None``
    when it is known (listed by the archive) and not on disk. ``footprint``
    is a sky polygon in degrees, or ``None`` when unknown."""
    name: str
    filter: str
    program: str
    path: Optional[str]
    selected: bool
    footprint: object = None
    date_obs: str = ''

    @property
    def on_disk(self):
        return self.path is not None


def _text(value):
    """A table cell as a string ('' for a masked or missing one)."""
    if value is None or np.ma.is_masked(value):
        return ''
    return str(value)


def jwst_rows(field):
    """The rows of a field whose raw files are kept by program and filter
    (``raw/<instrument>/<pid>/<filter>/``, with a ``manifest.ecsv`` per
    program): NIRCam and MIRI."""
    from campfire_pipeline.imaging.field import _extract_pid
    if field.raw_root is None:
        raise RuntimeError("setup_workspace() must be called first")
    suffix = field.raw_suffix
    filters = [f.lower() for f in field.filters]
    selected = {os.path.abspath(p) for filt in filters
                for p in field.get_uncal_files(filt)}
    globs = [p + '*' for p in field.files]

    def skips(filt):
        return [p + '*' for p in (
            list(field.skip) + list(field.excluded_exposures.get(filt, [])))]

    def wanted(name, filt):
        """What ``get_uncal_files`` would say of a file not on disk."""
        return (filt in filters
                and any(fnmatchcase(name, g) for g in globs)
                and not any(fnmatchcase(name, g) for g in skips(filt)))

    rows = {}
    pids = list(dict.fromkeys(
        pid for pid in (_extract_pid(p, field.pid_re) for p in field.files)
        if pid is not None))
    for pid in pids:
        pid_dir = os.path.join(field.raw_root, pid)
        manifest = os.path.join(pid_dir, MANIFEST_NAME)
        if os.path.exists(manifest):
            from astropy.table import Table
            table = Table.read(manifest, format='ascii.ecsv')
            for line in table:
                filename = _text(line['filename'])
                if not filename.endswith(suffix):
                    continue
                name = filename[:-len(suffix)]
                filt = _text(line['filter']).lower()
                path = os.path.abspath(os.path.join(pid_dir, filt, filename))
                on_disk = os.path.exists(path)
                footprint = polygon_from_sregion(
                    _text(line['s_region'])
                    if 's_region' in table.colnames else '')
                if footprint is None and on_disk:
                    footprint = read_sregion_polygon(path)
                rows[name] = Exposure(
                    name=name, filter=filt, program=pid,
                    path=path if on_disk else None,
                    selected=(path in selected) if on_disk
                    else wanted(name, filt),
                    footprint=footprint,
                    date_obs=(_text(line['date_obs'])
                              if 'date_obs' in table.colnames else ''))
        # raw files no manifest lists
        for path in sorted(glob(os.path.join(pid_dir, '*', '*' + suffix))):
            name = os.path.basename(path)[:-len(suffix)]
            if name in rows:
                continue
            path = os.path.abspath(path)
            rows[name] = Exposure(
                name=name, program=pid,
                filter=os.path.basename(os.path.dirname(path)).lower(),
                path=path, selected=path in selected,
                footprint=read_sregion_polygon(path))
    return [rows[name] for name in sorted(rows)]


def _pixel_polygon(footprint, grid):
    """*footprint* (sky) on *grid*'s pixels, or ``None`` when it does not
    project (the far side of the sky from the tangent point)."""
    from shapely.geometry import Polygon
    ra, dec = (np.asarray(v, float) for v in footprint.exterior.coords.xy)
    try:
        x, y = grid.world_to_pixel(ra, dec)
    except Exception:
        return None
    if not (np.all(np.isfinite(x)) and np.all(np.isfinite(y))):
        return None
    return Polygon(np.column_stack([x, y]))


def _stepped_tiles(outline, step, size, pad, name):
    """The tiles of a stepped grid that *outline* (pixels, tile index ``k``
    spanning ``[step*k - 0.5, step*k + size - 0.5]`` per axis) touches,
    within *pad* pixels. ``name(kx, ky)`` gives a tile's name, or ``None``
    for one that does not exist."""
    from shapely.geometry import box
    x0, y0, x1, y1 = outline.bounds
    out = []
    for kx in range(int(np.floor((x0 - pad - size[0] + 0.5) / step[0])) + 1,
                    int(np.floor((x1 + pad + 0.5) / step[0])) + 1):
        for ky in range(int(np.floor((y0 - pad - size[1] + 0.5) / step[1])) + 1,
                        int(np.floor((y1 + pad + 0.5) / step[1])) + 1):
            tile = name(kx, ky)
            if tile is None:
                continue
            cell = box(step[0] * kx - 0.5 - pad, step[1] * ky - 0.5 - pad,
                       step[0] * kx + size[0] - 0.5 + pad,
                       step[1] * ky + size[1] - 0.5 + pad)
            if outline.intersects(cell):
                out.append(tile)
    return out


class Inventory:
    """The exposures of one field and instrument (module docstring)."""

    def __init__(self, field, rows):
        self.field = field
        self.rows = list(rows)
        self._finders = {}

    def select(self, filters=None, selected=True, on_disk=None):
        """The rows of *filters* (all when ``None``); by default the
        selected ones. ``selected`` / ``on_disk`` of ``None`` take either."""
        want = {f.lower() for f in filters} if filters else None
        return [r for r in self.rows
                if (want is None or r.filter in want)
                and (selected is None or r.selected == selected)
                and (on_disk is None or r.on_disk == on_disk)]

    # -- which tiles a footprint touches ------------------------------------

    def _finder(self, grid_name):
        """``footprint -> [tile names]`` for one grid of the field."""
        if grid_name in self._finders:
            return self._finders[grid_name]
        from shapely.geometry import Polygon

        from campfire_pipeline.imaging.grid import TileGrid
        field, g = self.field, self.field.grids[grid_name]
        pad_deg = DEFAULT_TILE_BUFFER_DEG
        declared = [(t, Polygon(field.get_tile_corners(t)).buffer(pad_deg))
                    for t in g['tiles']]

        def listed(footprint):
            return [t for t, poly in declared if poly.intersects(footprint)]

        stepped = None
        if g.get('kind') == 'rule':
            rule = g['rule']
            scale = int(rule.pixel_scale[:-3]) / 1000.0
            grid = TileGrid(
                crval=tuple(rule.tangent_point),
                crpix=tuple(n / 2 - 0.5 for n in rule.naxis),
                shape=tuple(rule.naxis), rotation=rule.rotation,
                pixel_scale=scale)
            step, size = rule.step, rule.naxis

            def name(kx, ky):
                ix, iy = kx + 50, ky + 50
                if 0 <= ix <= _INDEX_MAX and 0 <= iy <= _INDEX_MAX:
                    return rule.tile_name(ix, iy)
                return None
            stepped = (grid, step, size, pad_deg * 3600 / scale, name)
        elif g.get('region'):
            from campfire_pipeline.imaging import skycells
            region = g['region']
            grid = skycells.region_grid(region)

            def name(kx, ky):
                if 0 <= kx <= _INDEX_MAX and 0 <= ky <= _INDEX_MAX:
                    return f'{region}x{kx:02d}y{ky:02d}'
                return None
            stepped = (grid, (skycells.STEP,) * 2, (skycells.NXY,) * 2,
                       pad_deg * 3600 / 0.055, name)

        def find(footprint):
            tiles = listed(footprint)
            if stepped is not None:
                grid, step, size, pad, name = stepped
                outline = _pixel_polygon(footprint, grid)
                if outline is not None:
                    tiles += [t for t in _stepped_tiles(
                        outline, step, size, pad, name) if t not in tiles]
            return tiles

        self._finders[grid_name] = find
        return find

    def tiles_of(self, exposure, grid=None):
        """The tiles of *grid* (the default grid) that *exposure* touches."""
        if exposure.footprint is None:
            return []
        return self._finder(grid or self.field.default_grid)(exposure.footprint)

    def coverage(self, grid=None, filters=None, selected=True, on_disk=None):
        """``{tile: {filter: [Exposure]}}`` for the tiles of *grid* (the
        default grid) that the chosen rows touch (:meth:`select`). Tiles in
        name order; an exposure with no known footprint is in none."""
        grid = grid or self.field.default_grid
        if grid not in self.field.grids:
            raise ValueError(
                f"Field '{self.field.name}' has no grid '{grid}'. Its "
                f"grids: {', '.join(self.field.grids)}.")
        out = {}
        for row in self.select(filters, selected=selected, on_disk=on_disk):
            for tile in self.tiles_of(row, grid):
                out.setdefault(tile, {}).setdefault(row.filter, []).append(row)
        return {tile: out[tile] for tile in sorted(out)}
