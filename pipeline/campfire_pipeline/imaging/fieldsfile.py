"""
``fields.toml``, version 2: reading the file and a field's tiling.

The file opens with ``config_version = 2``; every other top-level table is a
field. A field has a ``tiling`` table and one table per instrument::

    config_version = 2

    [cosmos.tiling]
    default = "cw"                  # needed when there is more than one grid

    [cosmos.tiling.cw]              # a grid: one tangent plane
    tangent_point = [150.116, 2.201]
    rotation = 20
    [cosmos.tiling.cw.tiles.A1.30mas]
    crpix = [-22990, 23090]
    naxis = [19200, 24910]

    [cosmos.tiling.primer]          # another grid, here of one tile
    tangent_point = [150.125, 2.333]
    [cosmos.tiling.primer.tiles.primer.30mas]
    ...

    [cosmos.tiling.cells]           # a grid by reference: the Roman sky map
    skymap = "roman"                # (its tiles are the region's sky cells;
    region = "149p03"               # `tiles` may add others on its plane)

    [cosmos.nircam]                 # filters, files, skip, epochs, rgb and
    filters = [...]                 # step overrides, per instrument
    files = [...]

    [cosmos.miri]
    ...

A grid is one tangent plane: its tiles share its ``tangent_point`` and
``rotation``. Tile names are unique across a field's grids. The default grid
is the one FitsGL composites and the one a reference catalog is extracted on.

Version 1 (no ``config_version``; NIRCam's keys and the tiles directly in the
field table) is refused, with :data:`CONVERSION_NOTES`.
"""

import toml

CONFIG_VERSION = 2
SKYMAPS = ('roman',)
_GRID_KEYS = {'tangent_point', 'rotation', 'tiles', 'skymap', 'region'}

CONVERSION_NOTES = """\
To convert a version 1 fields.toml by hand:

  1. Add `config_version = 2` as the first line of the file.
  2. Move the field's tiles into a grid. For tiles that share the field's
     tangent point:
         [<field>.tiling.<grid>]
         tangent_point = [...]      # was [<field>].tangent_point
         rotation = ...             # was each tile's `rotation`
         [<field>.tiling.<grid>.tiles.<tile>.30mas]   # was [<field>.<tile>.30mas]
     A tile with a tangent point or rotation of its own becomes a grid of its
     own. With more than one grid, name the main one:
         [<field>.tiling]
         default = "<grid>"
  3. `region = "..."` becomes a grid by reference:
         [<field>.tiling.<grid>]
         skymap = "roman"
         region = "..."
  4. Move NIRCam's keys (filters, files, skip, epochs, rgb, wcs_shift and the
     step tables such as [<field>.align]) under [<field>.nircam].
  5. Remove `fiducial_tiles`: the default grid's tiles are that set.
"""


class ConfigVersionError(ValueError):
    """The fields file is not of the version this pipeline reads."""


def read(path):
    """``{field name: table}`` of the fields file at *path*."""
    with open(path, 'r') as f:
        data = toml.load(f)
    version = data.pop('config_version', None)
    if version != CONFIG_VERSION:
        found = ('has no `config_version` (version 1)' if version is None
                 else f'has config_version = {version!r}')
        raise ConfigVersionError(
            f"{path} {found}; this pipeline reads version {CONFIG_VERSION}."
            + (f"\n\n{CONVERSION_NOTES}" if version in (None, 1) else
               " Update campfire-pipeline."))
    stray = sorted(k for k, v in data.items() if not isinstance(v, dict))
    if stray:
        raise ValueError(
            f"{path}: top-level key(s) {stray} are not field tables.")
    return data


class Tiling:
    """A field's grids, read from its ``tiling`` table.

    ``grids`` is ``{grid: {'tangent_point', 'rotation', 'tiles': [names],
    'region'}}`` (``region`` is ``None`` for a grid by list), ``default`` the
    default grid's name. ``tiles`` is every grid's tile tables in one
    ``{tile: table}``, each carrying its grid's ``rotation`` and, off the
    default grid, its ``tangent_point``: the form the tile geometry reads.
    """

    def __init__(self, grids, default, tiles):
        self.grids = grids
        self.default = default
        self.tiles = tiles

    @property
    def tangent_point(self):
        return tuple(self.grids[self.default]['tangent_point'])

    @property
    def region(self):
        """The projection region of the field's sky-map grid, or ``None``."""
        for grid in self.grids.values():
            if grid['region']:
                return grid['region']
        return None

    def grid_of(self, tile):
        for name, grid in self.grids.items():
            if tile in grid['tiles']:
                return name
        return None


def tiling(name, fc):
    """The :class:`Tiling` of field *name*, given its table *fc*.

    A field named after a projection region of the Roman sky map
    (``261p72``) needs no ``tiling`` table: it sits on that region.
    """
    from campfire_pipeline.imaging import skycells
    table = fc.get('tiling')
    if table is None and skycells.is_region(name):
        table = {'skymap': {'skymap': 'roman', 'region': name}}
    if not isinstance(table, dict):
        raise ValueError(
            f"Field '{name}' needs a [{name}.tiling] table with at least one "
            f"grid, e.g. [{name}.tiling.main] with a `tangent_point`.")
    where = f"[{name}.tiling]"
    default = table.get('default')
    stray = sorted(k for k, v in table.items()
                   if k != 'default' and not isinstance(v, dict))
    if stray:
        raise ValueError(
            f"Field '{name}': {where} has key(s) {stray} that are not grids "
            "(a grid is a table; the only other key is `default`).")
    raw = {k: v for k, v in table.items() if k != 'default'}
    if not raw:
        raise ValueError(f"Field '{name}': {where} declares no grid.")
    if default is None:
        if len(raw) > 1:
            raise ValueError(
                f"Field '{name}': {where} has {len(raw)} grids "
                f"({', '.join(raw)}); name the main one with `default`.")
        default = next(iter(raw))
    elif default not in raw:
        raise ValueError(
            f"Field '{name}': {where}.default = {default!r} is not one of "
            f"its grids ({', '.join(raw)}).")

    grids, owner = {}, {}
    for grid, g in raw.items():
        at = f"[{name}.tiling.{grid}]"
        unknown = sorted(set(g) - _GRID_KEYS)
        if unknown:
            hint = (" (a grid made by rule is not read yet)"
                    if {'scheme', 'pixel_scale', 'naxis', 'overlap'}
                    & set(unknown) else "")
            raise ValueError(
                f"Field '{name}': {at} has unknown key(s) {unknown}{hint}. "
                f"Known: {sorted(_GRID_KEYS)}.")
        if 'skymap' in g:
            if g['skymap'] not in SKYMAPS:
                raise ValueError(
                    f"Field '{name}': {at}.skymap = {g['skymap']!r}; known "
                    f"sky maps: {', '.join(SKYMAPS)}.")
            extra = sorted(set(g) - {'skymap', 'region', 'tiles'})
            if extra:
                raise ValueError(
                    f"Field '{name}': {at} is a grid of the "
                    f"{g['skymap']} sky map, which fixes its geometry; "
                    f"remove {extra}.")
            region = g.get('region', name if skycells.is_region(name)
                           else None)
            if region is None or not skycells.is_region(region):
                raise ValueError(
                    f"Field '{name}': {at}.region = {region!r} is not a "
                    "projection region of the Roman sky map (e.g. 261p72)")
            tangent_point = tuple(skycells.region_tangent_point(region))
            rotation = 0
        else:
            if 'region' in g:
                raise ValueError(
                    f"Field '{name}': {at} has a `region` but no `skymap`; a "
                    'grid on the Roman sky map says `skymap = "roman"`.')
            if 'tangent_point' not in g:
                raise ValueError(
                    f"Field '{name}': {at} needs a `tangent_point` (or "
                    '`skymap = "roman"` and a `region`).')
            region = None
            tangent_point = tuple(g['tangent_point'])
            rotation = g.get('rotation', 0)
        tiles = g.get('tiles', {})
        if not isinstance(tiles, dict) or not all(
                isinstance(t, dict) for t in tiles.values()):
            raise ValueError(
                f"Field '{name}': {at}.tiles must be a table of tile tables.")
        for tile, t in tiles.items():
            moved = sorted({'tangent_point', 'rotation'} & set(t))
            if moved:
                raise ValueError(
                    f"Field '{name}': tile '{tile}' of grid '{grid}' sets "
                    f"{moved}; a grid is one tangent plane, so they are the "
                    f"grid's ({at}). A tile on another plane is another "
                    "grid.")
            if tile in owner:
                raise ValueError(
                    f"Field '{name}': tile '{tile}' is in both grid "
                    f"'{owner[tile]}' and grid '{grid}'; tile names are "
                    "unique in a field.")
            owner[tile] = grid
        grids[grid] = {'tangent_point': tangent_point, 'rotation': rotation,
                       'tiles': list(tiles), 'region': region,
                       '_tables': tiles}
    if sum(1 for g in grids.values() if g['region']) > 1:
        raise ValueError(
            f"Field '{name}': more than one grid on the Roman sky map; a "
            "field sits on one projection region.")

    flat = {}
    for grid, g in grids.items():
        for tile, t in g.pop('_tables', {}).items():
            entry = dict(t)
            entry['rotation'] = g['rotation']
            if grid != default:
                entry['tangent_point'] = list(g['tangent_point'])
            flat[tile] = entry
    return Tiling(grids, default, flat)
