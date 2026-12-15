"""The resolved record of a field's tiling: ``tiling.toml``.

A tile is named in ``fields.toml`` or by a rule, and code turns the name into
a WCS. Mosaics are named by tile, so a name must keep meaning the same
pixels: a changed rule, or a sky map that moves a cell, would otherwise shift
a tile without anything saying so. The record makes that an error.

``$CAMPFIRE_ROOT/reference/fields/<field>/tiling.toml`` (generated, never
edited) holds each grid's definition and the numbers of every tile that has
been built::

    version = 1
    default = "cos"

    [grids.cos]
    kind = "rule"
    scheme = 1
    tangent_point = [150.1163, 2.201]
    rotation = 0
    pixel_scale = "30mas"
    naxis = [20000, 20000]
    overlap = [400, 400]
    step = [19600, 19600]
    central_tile = "cosx50y50"

    [grids.cos.tiles.cosx50y50.30mas]     # added when the tile is first built
    crpix = [10000.5, 10000.5]
    naxis = [20000, 20000]

:func:`check` runs when mosaics are about to be made (``resample``): once
for every tile of the run, to compare what the code gives now with the
record, and then for each tile that has exposures, to add it.

- **A grid by rule or on the sky map** is resolved by code, so a difference
  stops the run. The message says what differs; if the change is meant, the
  mosaics on the old grid no longer match their names, and the reducer
  removes them and the grid's entry.
- **A grid by list** is written out in ``fields.toml``, so an edit there is
  the reducer's decision: the record follows it and the run says so. The
  mosaic manifests' own check then marks the old mosaics stale.

A sky cell named in full on a field with no grid on that region is recorded
under a grid named after the region.

The file is rewritten under a lock and replaced whole, so jobs of one array
can run :func:`check` at once.
"""

import math
import os
import re

import toml

from campfire_pipeline.common.io import log
from campfire_pipeline.common.ref_cache import file_lock
from campfire_pipeline.imaging import skycells

_SCALE_RE = re.compile(r'^\d+mas$')
VERSION = 1
FILENAME = 'tiling.toml'
_HEADER = ('# The resolved tiling of this field (cfpipe, imaging/tilingrecord.py).'
           '\n# Generated: do not edit.\n')
_RESOLVED = ('rule', 'skymap')


class TilingChanged(ValueError):
    """A tile or grid no longer resolves to what the record holds."""


def path(field):
    """Where *field*'s record is kept: under the root its workspace was set
    up in (``Field.setup_workspace``), else ``$CAMPFIRE_ROOT``."""
    from campfire_layout import field_reference_dir
    root = getattr(field, 'campfire_root', None)
    return str(field_reference_dir(field.name, root=root) / FILENAME)


def load(field):
    """The record as a dict, or an empty one."""
    p = path(field)
    if not os.path.exists(p):
        return {'version': VERSION, 'grids': {}}
    with open(p) as f:
        record = toml.load(f)
    if record.get('version') != VERSION:
        raise ValueError(
            f"{p} has version = {record.get('version')!r}; this pipeline "
            f"reads version {VERSION}. Update campfire-pipeline.")
    record.setdefault('grids', {})
    return record


def recorded_tiles(field, grid):
    """The tiles of *grid* the record holds, in the order they were built."""
    return list(load(field)['grids'].get(grid, {}).get('tiles', {}))


def grid_tiles(field, grid=None):
    """The tiles of *grid* (the default grid when ``None``) that a run
    builds when none are named. For a grid by list, the ones ``fields.toml``
    declares. For a grid by rule, the ones built before (the record) and
    then the ones the field's selected exposures on disk touch
    (``imaging/inventory.py``), which needs the field's workspace: without
    one, the built ones alone. Every declared tile for a field with no
    grids. ``ValueError`` for a grid the field does not have."""
    grids = getattr(field, 'grids', None)
    if not grids:
        return list(field.tiles.keys())
    name = grid or field.default_grid
    if name not in grids:
        raise ValueError(
            f"Field '{field.name}' has no grid '{name}'. Its grids: "
            f"{', '.join(grids)}.")
    if grids[name].get('kind') != 'rule':
        return list(grids[name]['tiles'])
    tiles = recorded_tiles(field, name)
    if getattr(field, 'raw_root', None) is not None:
        touched = field.inventory().coverage(name, filters=field.filters,
                                             on_disk=True)
        tiles += [t for t in touched if t not in tiles]
    return tiles


def no_tiles_message(field, grid=None):
    """Why :func:`grid_tiles` is empty and what to do, for an error."""
    name = grid or field.default_grid
    g = field.grids[name]
    if g.get('kind') == 'rule':
        return (f"Grid '{name}' of field '{field.name}' is made by rule, "
                f"and none of its tiles has been built or is touched by the "
                f"field's exposures on disk: download the data, or name the "
                f"tiles to build with --tiles (e.g. "
                f"{g['rule'].central_tile}, or a block {name}x49-51y49-51).")
    if g.get('kind') == 'skymap':
        return (f"Grid '{name}' of field '{field.name}' is on the Roman sky "
                f"map: name the cells to build with --tiles (e.g. x68y60, "
                f"or a block x66-70y58-62).")
    return f"Grid '{name}' of field '{field.name}' has no tiles."


def _grid_key(field, tile):
    """The record's grid name for *tile*: its grid, or for a sky cell the
    field's grid on that region, else the region's name."""
    grid = field.grid_of(tile)
    if grid is not None:
        return grid
    m = skycells.SKYCELL_RE.match(str(tile))
    if m is None:
        return None
    for name, g in field.grids.items():
        if g.get('region') == m['prefix']:
            return name
    return m['prefix']


def _grid_entry(field, key):
    """What defines grid *key*, as the record holds it."""
    g = field.grids.get(key)
    if g is None:                        # a region the field has no grid on
        return {'kind': 'skymap', 'skymap': 'roman', 'region': key,
                'version': skycells.TILE_VERSION,
                'tangent_point': list(skycells.region_tangent_point(key)),
                'rotation': 0}
    entry = {'kind': g['kind'],
             'tangent_point': list(g['tangent_point']),
             'rotation': g['rotation']}
    if g['kind'] == 'rule':
        rule = g['rule']
        entry.update(scheme=rule.scheme, pixel_scale=rule.pixel_scale,
                     naxis=list(rule.naxis), overlap=list(rule.overlap),
                     step=list(rule.step), central_tile=rule.central_tile)
    elif g['kind'] == 'skymap':
        entry.update(skymap='roman', region=g['region'],
                     version=skycells.TILE_VERSION)
    return entry


def _tile_entry(field, tile):
    """The numbers of *tile*: ``{scale: {crpix, naxis}}``, as declared or as
    the rule or sky map gives them."""
    table = field._tile(tile)
    return {k: {'crpix': list(v['crpix']), 'naxis': list(v['naxis'])}
            for k, v in table.items()
            if _SCALE_RE.match(k) and isinstance(v, dict)
            and 'crpix' in v and 'naxis' in v}


def _same(a, b):
    """Equality that survives a round trip through TOML."""
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(_same(a[k], b[k]) for k in a)
    if isinstance(a, (list, tuple)) and isinstance(b, (list, tuple)):
        return len(a) == len(b) and all(_same(x, y) for x, y in zip(a, b))
    number = (int, float)
    if (isinstance(a, number) and isinstance(b, number)
            and not isinstance(a, bool) and not isinstance(b, bool)):
        return math.isclose(a, b, rel_tol=1e-12, abs_tol=1e-9)
    return a == b


def _differences(old, new):
    return '; '.join(
        f"{k}: {old.get(k)!r} recorded, {new.get(k)!r} now"
        for k in sorted(set(old) | set(new))
        if not _same(old.get(k), new.get(k)))


def _merge(field, record, tiles, p):
    """Compare *tiles* and their grids with *record* and add what is new.
    Returns ``(changed, notes)``; raises :class:`TilingChanged`."""
    changed, notes = False, []
    if field.default_grid and record.get('default') != field.default_grid:
        record['default'] = field.default_grid
        changed = True
    by_grid = {}
    for tile in tiles:
        key = _grid_key(field, tile)
        if key is not None:
            by_grid.setdefault(key, []).append(tile)
    for key, names in by_grid.items():
        now = _grid_entry(field, key)
        held = record['grids'].get(key)
        if held is None:
            held = record['grids'][key] = dict(now, tiles={})
            changed = True
        held.setdefault('tiles', {})
        was = {k: v for k, v in held.items() if k != 'tiles'}
        if not _same(was, now):
            if 'rule' in (was.get('kind'), now['kind']) or 'skymap' in (
                    was.get('kind'), now['kind']):
                raise TilingChanged(
                    f"Field '{field.name}': grid '{key}' is not the grid "
                    f"its mosaics were built on ({_differences(was, now)}). "
                    f"Its tile names would now mean other pixels. To keep "
                    f"the mosaics, restore the grid in fields.toml, or give "
                    f"the new grid another name. To replace them, remove "
                    f"the grid's mosaics and delete [grids.{key}] from {p}.")
            notes.append(f"grid '{key}' changed ({_differences(was, now)}); "
                         "its mosaics are on the old grid")
            held.update(now)
            for k in set(was) - set(now):
                del held[k]
            changed = True
        for tile in names:
            entry = _tile_entry(field, tile)
            had = held['tiles'].get(tile)
            if had is None:
                held['tiles'][tile] = entry
                changed = True
            elif not _same(had, entry):
                if now['kind'] in _RESOLVED and tile not in field.tiles:
                    raise TilingChanged(
                        f"Field '{field.name}': tile '{tile}' of grid "
                        f"'{key}' no longer resolves to the pixels it was "
                        f"built on ({_differences(had, entry)}), though "
                        f"the grid's definition is the same: the code that "
                        f"places its tiles has changed. Nothing was built. "
                        f"Report this; {p} holds the numbers the mosaics "
                        f"were made with.")
                notes.append(f"tile '{tile}' changed "
                             f"({_differences(had, entry)}); its mosaics "
                             "are on the old tile")
                held['tiles'][tile] = entry
                changed = True
    return changed, notes


def check(field, tiles, add=True):
    """Hold *tiles* (names in full) against *field*'s record, and add the
    ones it does not have (with ``add=False``, only hold them against it).
    :class:`TilingChanged` if a tile made by rule or by the sky map, or such
    a grid, no longer resolves as recorded.

    A field with no grids, or whose workspace is not set up, keeps no
    record: one is written in a workspace's root and nowhere else. (Reading
    one, as :func:`grid_tiles` does, needs no workspace.)"""
    if (not tiles or not getattr(field, 'grids', None)
            or getattr(field, 'campfire_root', None) is None):
        return
    p = path(field)
    # The usual case, a record that already agrees, needs no lock.
    changed, _ = _merge(field, load(field), tiles, p)
    if not changed or not add:
        return
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with file_lock(p + '.lock'):
        record = load(field)
        changed, notes = _merge(field, record, tiles, p)
        if not changed:
            return
        tmp = f'{p}.{os.getpid()}.tmp'
        with open(tmp, 'w') as f:
            f.write(_HEADER)
            toml.dump(record, f)
        os.replace(tmp, p)
    for note in notes:
        log(f"tiling record: {note}")
