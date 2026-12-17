"""Where a field stands, by tile: ``cfpipe <instrument> status --by tile``.

One line per tile of a grid, one column per filter. A cell counts the
selected exposures that touch the tile (``imaging/inventory.py``) and says
how far they have come::

    tile        f277w        f444w
    cosx49y50   212 built    212 stale
    cosx50y50   240 built    240 to build
    cosx51y50   96 raw only  96 raw only

- ``not on disk``: the field selects them and none is downloaded.
- ``raw only``: none of those on disk has been processed.
- ``to build``: processed exposures and no mosaic of the tile.
- ``built``: the tile's mosaic has a manifest.
- ``stale`` (with ``--check`` only): the mosaic is not what the current
  exposures and config would give (``manifest.get_stale_tiles``, which opens
  each exposure and so takes a while); the reasons are listed under the
  table. Not checked for Roman sky cells: for a region field the
  command lists its blocks under the table, with the cells that are current
  (``roman/plan.py:block_report``).

With ``--epoch`` the table is the epoch's: its exposures and its mosaics.

Everything but ``--check`` reads file names and manifests only. The
footprints are the archive's, padded (``inventory``), so a tile at the very
edge of the data can be listed with a count and still have no exposure once
``resample`` selects with the real WCS.
"""

import os
from dataclasses import dataclass

NOT_ON_DISK = 'not on disk'
RAW_ONLY = 'raw only'
TO_BUILD = 'to build'
BUILT = 'built'
STALE = 'stale'

# What to run next for a state, most pressing first.
_NEXT = ((NOT_ON_DISK, 'download'), (RAW_ONLY, 'process'),
         (TO_BUILD, 'combine'), (STALE, 'combine'))


@dataclass(frozen=True)
class Cell:
    """One tile and filter: ``n`` selected exposures touch it. ``reasons``
    says why a stale one is."""
    n: int
    state: str
    reasons: tuple = ()

    def __str__(self):
        return f'{self.n} {self.state}'


def manifest_path(field, config, filter_name, tile, epoch=None):
    """The manifest of *tile*'s mosaic in one filter (the full field's, or
    *epoch*'s)."""
    from campfire_pipeline.config import get_step_config
    from campfire_pipeline.imaging.manifest import build_mosaic_name
    from campfire_pipeline.imaging.steps.resample import _resolve_pixel_scale
    resample = get_step_config('resample', config, field)
    _, scale = _resolve_pixel_scale(
        field.tile_pixel_scale(tile) or resample.get('pixel_scale', '60mas'))
    name = build_mosaic_name(filter_name, field.name, scale, tile,
                             epoch=epoch, template=resample.get('mosaic_name'))
    return os.path.join(field.filter_dir(filter_name),
                        f'{name}_manifest.json')


def _stale_tiles(field, config, filter_name, tiles, epoch=None):
    """``{tile: reasons}`` for the tiles of *tiles* whose mosaic the stale
    check rejects."""
    from campfire_pipeline.config import get_step_config
    from campfire_pipeline.imaging.manifest import get_stale_tiles
    resample = get_step_config('resample', config, field)
    wrapped = {'resample': resample,
               'files_to_skip': resample.get('files_to_skip', [])}
    return {r['tile']: tuple(r['reasons']) for r in get_stale_tiles(
        field, filter_name, wrapped, tiles=list(tiles), epoch=epoch)
        if r['stale']}


def tile_status(field, config, grid=None, filters=None, check=False,
                epoch=None):
    """``{tile: {filter: Cell}}`` for the tiles of *grid* (the default grid)
    that *field*'s selected exposures touch, in *filters* (the field's)."""
    filters = [f.lower() for f in (filters or field.filters)]
    coverage = field.inventory().coverage(grid, filters=filters)
    members = None
    if epoch:
        # an epoch is told on processed exposures
        members = {os.path.abspath(p) for filt in filters
                   for p in field.get_exposure_files(filt, epoch=epoch)}
    processed = {}

    def is_processed(row):
        if row.name not in processed:
            processed[row.name] = row.on_disk and os.path.exists(
                field.canonical_path(row))
        return processed[row.name]

    out, built = {}, {}
    for tile, by_filter in coverage.items():
        for filt, rows in by_filter.items():
            if members is not None:
                rows = [r for r in rows if os.path.abspath(
                    field.canonical_path(r)) in members]
                if not rows:
                    continue
            if os.path.exists(manifest_path(field, config, filt, tile, epoch)):
                state = BUILT
                built.setdefault(filt, []).append(tile)
            elif any(is_processed(r) for r in rows):
                state = TO_BUILD
            elif any(r.on_disk for r in rows):
                state = RAW_ONLY
            else:
                state = NOT_ON_DISK
            out.setdefault(tile, {})[filt] = Cell(len(rows), state)
    if check:
        for filt, tiles in built.items():
            # a sky cell (the one tile with a scale of its own) is not checked
            tiles = [t for t in tiles if field.tile_pixel_scale(t) is None]
            if not tiles:
                continue
            for tile, reasons in _stale_tiles(
                    field, config, filt, tiles, epoch).items():
                out[tile][filt] = Cell(out[tile][filt].n, STALE, reasons)
    return out


def by_tile(field, config, grid=None, filters=None, check=False, epoch=None):
    """The lines of the by-tile table of *field*: the table, why each stale
    mosaic is stale, and the command to run next. Empty when no selected
    exposure touches the grid."""
    from campfire_pipeline.imaging.orchestrate import cli_name
    status = tile_status(field, config, grid=grid, filters=filters,
                         check=check, epoch=epoch)
    columns = [f.lower() for f in (filters or field.filters)
               if any(f.lower() in by for by in status.values())]
    if not columns:
        return []
    head = ['tile'] + columns
    table = [head] + [
        [tile] + [str(status[tile].get(col, '-')) for col in columns]
        for tile in sorted(status)]
    widths = [max(len(row[i]) for row in table) for i in range(len(head))]
    lines = ['   '.join(v.ljust(w) for v, w in zip(row, widths)).rstrip()
             for row in table]

    stale = [(tile, col, status[tile][col].reasons)
             for tile in sorted(status) for col in columns
             if col in status[tile] and status[tile][col].state == STALE]
    if stale:
        lines += ['', 'Stale:'] + [
            f"  {col} {tile}: {'; '.join(reasons) or 'changed'}"
            for tile, col, reasons in stale]

    states = {c.state for by in status.values() for c in by.values()}
    for state, command in _NEXT:
        if state not in states:
            continue
        extra = ''
        if command == 'combine':
            # combine builds the default grid, and the full field, unless told
            if grid and grid != field.default_grid:
                extra += f' --grid {grid}'
            if epoch:
                extra += f' --epoch {epoch}'
        lines += ['', f'Next: cfpipe {cli_name(field)} {command} '
                      f'--field {field.name}{extra}']
        break
    return lines
