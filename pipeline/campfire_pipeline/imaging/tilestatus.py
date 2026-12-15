"""Where a field stands, by tile: ``cfpipe status <field>``.

One line per tile of a grid, one column per instrument and filter. A cell
counts the selected exposures that touch the tile (``imaging/inventory.py``)
and says how far they have come::

    tile        nircam f444w   miri f770w   romanwfi f158
    cosx49y50   212 built      -            38 to build
    cosx50y50   240 built      16 built     41 raw only

- ``not on disk``: the field selects them and none is downloaded.
- ``raw only``: none of those on disk has been processed.
- ``to build``: processed exposures and no mosaic of the tile.
- ``built``: the tile's mosaic has a manifest.
- ``stale`` (with ``--check`` only): the mosaic is not what the current
  exposures and config would give (``manifest.get_stale_tiles``, which opens
  each exposure and so takes a while). Not checked for Roman sky cells,
  whose check is ``cfpipe romanwfi plan``.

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
    """One tile and filter: ``n`` selected exposures touch it."""
    n: int
    state: str

    def __str__(self):
        return f'{self.n} {self.state}'


def manifest_path(field, config, filter_name, tile):
    """The manifest of *tile*'s full-field mosaic in one filter."""
    from campfire_pipeline.config import get_step_config
    from campfire_pipeline.imaging.manifest import build_mosaic_name
    from campfire_pipeline.imaging.steps.resample import _resolve_pixel_scale
    resample = get_step_config('resample', config, field)
    _, scale = _resolve_pixel_scale(
        field.tile_pixel_scale(tile) or resample.get('pixel_scale', '60mas'))
    name = build_mosaic_name(filter_name, field.name, scale, tile,
                             template=resample.get('mosaic_name'))
    return os.path.join(field.filter_dir(filter_name),
                        f'{name}_manifest.json')


def _stale_tiles(field, config, filter_name, tiles):
    """The tiles of *tiles* whose mosaic the stale check rejects."""
    from campfire_pipeline.config import get_step_config
    from campfire_pipeline.imaging.manifest import get_stale_tiles
    resample = get_step_config('resample', config, field)
    wrapped = {'resample': resample,
               'files_to_skip': resample.get('files_to_skip', [])}
    return {r['tile'] for r in get_stale_tiles(
        field, filter_name, wrapped, tiles=list(tiles)) if r['stale']}


def tile_status(field, config, grid=None, check=False):
    """``{tile: {filter: Cell}}`` for the tiles of *grid* (the default grid)
    that *field*'s selected exposures touch."""
    coverage = field.inventory().coverage(grid, filters=field.filters)
    processed = {}

    def is_processed(row):
        if row.name not in processed:
            processed[row.name] = row.on_disk and os.path.exists(
                field.canonical_path(row))
        return processed[row.name]

    out, built = {}, {}
    for tile, by_filter in coverage.items():
        for filt, rows in by_filter.items():
            if os.path.exists(manifest_path(field, config, filt, tile)):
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
            for tile in _stale_tiles(field, config, filt, tiles):
                out[tile][filt] = Cell(out[tile][filt].n, STALE)
    return out


def by_tile(fields, grid=None, check=False):
    """The lines of the by-tile table for *fields*, a list of ``(config,
    field)`` (one per instrument of one field), and the commands to run
    next. Returns ``(lines, next_commands)``."""
    columns, cells, absent = [], {}, {}
    for config, field in fields:
        # the programs with selected exposures still to download
        absent[field.instrument] = sorted(
            {r.program for r in field.inventory().select(
                field.filters, on_disk=False)},
            key=lambda p: (len(p), p))
        status = tile_status(field, config, grid=grid, check=check)
        for filt in field.filters:
            filt = filt.lower()
            if not any(filt in by for by in status.values()):
                continue
            columns.append((field.instrument, filt))
            for tile, by in status.items():
                if filt in by:
                    cells.setdefault(tile, {})[(field.instrument, filt)] = (
                        by[filt])
    if not columns:
        return [], []
    tiles = sorted(cells)
    head = ['tile'] + [f'{inst} {filt}' for inst, filt in columns]
    table = [head] + [
        [tile] + [str(cells[tile].get(col, '-')) for col in columns]
        for tile in tiles]
    widths = [max(len(row[i]) for row in table) for i in range(len(head))]
    lines = ['   '.join(v.ljust(w) for v, w in zip(row, widths)).rstrip()
             for row in table]

    name = fields[0][1].name
    # combine builds the default grid unless told
    shown = grid if grid and grid != fields[0][1].default_grid else None
    nxt = []
    for inst in dict.fromkeys(inst for inst, _ in columns):
        states = {c.state for by in cells.values()
                  for (i, _), c in by.items() if i == inst}
        for state, command in _NEXT:
            if state not in states:
                continue
            if command != 'download':
                nxt.append(f'cfpipe {inst} {command} --field {name}'
                           + (f' --grid {shown}'
                              if shown and command == 'combine' else ''))
            elif inst == 'romanwfi':    # the one download by field
                nxt.append(f'cfpipe download --instrument {inst} '
                           f'--field {name}')
            else:
                nxt += [f'cfpipe download --instrument {inst} --program {p}'
                        for p in absent[inst]]
            break
    return lines, nxt
