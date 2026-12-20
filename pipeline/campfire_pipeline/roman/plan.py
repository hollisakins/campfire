"""What a field on a projection region has to make, block by block.

A survey area is a field with a ``region``: its tiles are the region's sky
cells, drizzled in blocks (``imaging/blocks.py``). This module says, from
the Level 2 index alone (``roman/disk_index.py``: no exposure is opened),
which cells the field's Level 2 files cover, how those cells fall into
blocks, and which exposures each block needs. The blocks are the work units
a combine of the field is cut into (``combine --shard``,
``imaging/shard.py``).

A block's exposures are of two kinds:

* its **inputs**: the Level 2 files whose footprint comes within
  ``blocks.SELECT_MARGIN`` pixels of one of its cells, the rule the resample
  chooses a cell's inputs by;
* what those are **compared with** in the outlier pass
  (``nircam.steps.outlier.block_comparison_sets``: the exposures of the same
  program whose outlines come near an input's). An input's flags depend on
  every one of them, whichever block asks, so a job must have them all
  processed to give the flags any other job would.

A cell is the field's when it has an input and touches the region's share of
the sky (``skycells.region_box``): the cells further out are a neighbouring
region's sky.

**Which cells are current.** A cell's manifest records a token
(:func:`cell_tokens`) of everything its pixels come from that can be told
without an exposure: for each input and each exposure it is compared with,
the Level 2 file's identity, its row in the field's map table and its user
mask; and the configuration (every hashed step, the resample, whether the
field aligns). A cell whose manifest carries the token computed now, and
whose science file is there, is current (:func:`current_cells`): a shard
skips blocks that have only such cells, after a scratch purge as before
it. The token says the causes are the same, not that the files were
checked: a job that runs anyway still compares its inputs as every combine
does.
"""

from dataclasses import dataclass, field as _dc_field

import numpy as np

from campfire_pipeline.imaging import blocks as _blocks
from campfire_pipeline.imaging import skycells


@dataclass
class Block:
    """A block of a region's cells and the Level 2 files it needs."""
    name: str                    # e.g. 268p65x64-67y56-59: its square
    cells: list                  # the cells with coverage, sorted
    inputs: list = _dc_field(default_factory=list)      # Level 2 paths
    compared: list = _dc_field(default_factory=list)    # inputs and more

    @property
    def tiles(self):
        """The cells as ``--tiles`` takes them, relative to the region."""
        return [c[len(skycells.SKYCELL_RE.match(c)['prefix']):]
                for c in self.cells]


def _on_grid(corners, grid):
    ra = np.array([c[0] for c in corners], float)
    dec = np.array([c[1] for c in corners], float)
    x, y = grid.world_to_pixel(ra, dec)
    return np.column_stack([x, y])


def cell_coverage(field, filter_name):
    """``{cell: [Level 2 paths]}`` for the cells of the field's region its
    Level 2 files of one filter cover, each with its inputs, sorted."""
    from shapely.geometry import Polygon, box

    from campfire_pipeline.roman import download
    from campfire_pipeline.roman.disk_index import l2_name

    region = field.region
    if not region:
        raise ValueError(f"field '{field.name}' has no region: only a field "
                         f"on a projection region is cut into sky cells")
    grid = skycells.region_grid(region)
    _, _, share = download.region_area(region, pad_deg=0.0)
    ra0, dec0 = skycells.region_tangent_point(region)
    rows = field.l2_index()
    margin = _blocks.SELECT_MARGIN
    step, nxy = skycells.STEP, skycells.NXY
    cells, kept = {}, {}
    for path in field.get_l2_files(filter_name):
        corners = download.footprint(rows[l2_name(path)]['footprint'])
        if corners is None:
            continue
        outline = Polygon(_on_grid(corners, grid))
        x0, y0, x1, y1 = outline.bounds
        # a cell spans [step * i, step * i + nxy), and takes inputs within
        # the margin of it
        for ix in range(int(np.floor((x0 - margin - nxy) / step)) + 1,
                        int(np.floor((x1 + margin) / step)) + 1):
            for iy in range(int(np.floor((y0 - margin - nxy) / step)) + 1,
                            int(np.floor((y1 + margin) / step)) + 1):
                if not (0 <= ix <= 99 and 0 <= iy <= 99):
                    continue
                name = f'{region}x{ix:02d}y{iy:02d}'
                if name not in kept:
                    sky = _blocks.cell_sky_polygon(name, margin=0)
                    kept[name] = Polygon(
                        download._project(sky, ra0, dec0)).intersects(share)
                if not kept[name]:
                    continue
                cell = box(step * ix - 0.5 - margin, step * iy - 0.5 - margin,
                           step * ix + nxy - 0.5 + margin,
                           step * iy + nxy - 0.5 + margin)
                if outline.intersects(cell):
                    cells.setdefault(name, []).append(path)
    return {c: sorted(cells[c]) for c in sorted(cells)}


def block_name(cells):
    """A block's name: its region and the square of cells it spans."""
    m = [skycells.SKYCELL_RE.match(c) for c in cells]
    xs = sorted({int(v['ix']) for v in m})
    ys = sorted({int(v['iy']) for v in m})

    def span(v):
        return f'{v[0]:02d}' if len(v) == 1 else f'{v[0]:02d}-{v[-1]:02d}'
    return f"{m[0]['prefix']}x{span(xs)}y{span(ys)}"


def field_blocks(field, filter_name, block_cells=4, compare='program',
                 tiles=None):
    """The field's blocks of one filter (:class:`Block`), in a fixed order:
    its covered cells (of *tiles* when given) in squares of *block_cells*,
    each with its inputs and what the outlier pass compares them with."""
    from campfire_pipeline.imaging.steps.outlier import block_comparison_sets
    from campfire_pipeline.roman.disk_index import l2_name

    coverage = cell_coverage(field, filter_name)
    if tiles is not None:
        wanted = set(tiles)
        coverage = {c: v for c, v in coverage.items() if c in wanted}
    every = field.get_l2_files(filter_name)
    rows = field.l2_index()
    sets, _ = block_comparison_sets(
        every, [rows[l2_name(p)]['footprint'] for p in every],
        compare=compare)
    out = []
    for cells in _blocks.group_cells(list(coverage), block_cells):
        inputs = sorted({p for c in cells for p in coverage[c]})
        compared = sorted({q for p in inputs for q in sets[p]})
        out.append(Block(name=block_name(cells), cells=cells, inputs=inputs,
                         compared=compared))
    return out


def config_blocks(field, config, filter_name, tiles=None):
    """:func:`field_blocks` with the block size and the comparison rule of
    the configuration (``[romanwfi.resample] block_cells``,
    ``[romanwfi.outlier] compare``)."""
    from campfire_pipeline.config import get_step_config
    from campfire_pipeline.imaging.steps.outlier import compare_of
    resample = get_step_config('resample', config, field)
    outlier = get_step_config('outlier', config, field)
    return field_blocks(
        field, filter_name, block_cells=int(resample.get('block_cells', 4)),
        compare=compare_of(outlier), tiles=tiles)


def find_block(field, config, filter_name, name):
    """The block called *name* (with or without the region's prefix)."""
    wanted = str(name)
    if not wanted.startswith(str(field.region)):
        wanted = f'{field.region}{wanted}'
    found = config_blocks(field, config, filter_name)
    for block in found:
        if block.name == wanted:
            return block
    raise ValueError(
        f"field '{field.name}' has no block '{name}' in {filter_name} "
        f"({len(found)} block(s); `cfpipe romanwfi status --field "
        f"{field.name} --by tile` lists them)")


def missing_exposures(field, block):
    """The Level 2 files of *block* whose canonical exposure is not on
    disk."""
    import os
    return [p for p in block.compared
            if not os.path.exists(field.exposure_path(p))]


def cell_tokens(field, config, filter_name):
    """``{cell: token}`` for the field's covered cells of one filter: a
    digest of what each cell is made from (module docstring)."""
    import hashlib
    import json
    import os

    from campfire_pipeline.config import (
        get_step_config, step_config_hashes,
    )
    from campfire_pipeline.imaging.manifest import _resample_config_hash
    from campfire_pipeline.imaging.steps import apply_masks
    from campfire_pipeline.imaging.steps.outlier import (
        block_comparison_sets, compare_of)
    from campfire_pipeline.roman import align
    from campfire_pipeline.roman.disk_index import l2_name

    resample = get_step_config('resample', config, field)
    outlier = get_step_config('outlier', config, field)
    aligned = bool(get_step_config('align', config, field)
                   .get('enabled', True))
    common = json.dumps({
        'steps': step_config_hashes(config, field),
        'resample': _resample_config_hash(resample, skycells.PIXEL_SCALE),
        'aligned': aligned,
    }, sort_keys=True, default=str)

    rows = field.l2_index()
    every = field.get_l2_files(filter_name)
    maps = {}
    table = align.read_table(field, filter_name) if aligned else None
    if table is not None:
        for row in table:
            # a fit's key, or for a table without one (the tie) its numbers
            maps[str(row['name'])] = (
                str(row['key']) if 'key' in table.colnames else
                ' '.join(repr(float(row[k])) for k in align.MAP_KEYS))

    state = {}
    for path in every:
        row = rows[l2_name(path)]
        canonical = field.exposure_path(path)
        state[path] = '|'.join([
            os.path.basename(canonical), str(row['file_date']),
            str(row['size']), str(maps.get(os.path.basename(canonical))),
            str(apply_masks.reg_hash(
                apply_masks.reg_file_for(canonical, field.mask_dir)))])
    sets, _ = block_comparison_sets(
        every, [rows[l2_name(p)]['footprint'] for p in every],
        compare=compare_of(outlier))
    # an input with what it is compared with, once per exposure
    with_set = {p: hashlib.sha256('\n'.join(
        [state[p]] + [state[q] for q in sets[p]]).encode()).hexdigest()
        for p in every}
    tokens = {}
    for cell, inputs in cell_coverage(field, filter_name).items():
        text = '\n'.join([cell, common] + [with_set[p] for p in inputs])
        tokens[cell] = hashlib.sha256(text.encode()).hexdigest()[:24]
    return tokens


def cell_manifest_path(field, config, filter_name, cell):
    """``(manifest, science file)`` of a cell's mosaic."""
    import os

    from campfire_pipeline.config import get_step_config
    from campfire_pipeline.imaging.manifest import build_mosaic_name
    resample = get_step_config('resample', config, field)
    name = build_mosaic_name(filter_name, field.name, skycells.PIXEL_SCALE,
                             cell, template=resample.get('mosaic_name'))
    base = os.path.join(field.filter_dir(filter_name), name)
    return f'{base}_manifest.json', f'{base}_sci.fits'


def current_cells(field, config, filter_name):
    """The covered cells of the field that are current (module docstring):
    the manifest carries today's token and the cell was finished.

    Finished: the manifest lists the cell's science, error and weight files
    (the resample records a mosaic's files last, after writing them, and a
    rebuild starts from a manifest that lists none), and each is on disk at
    the recorded size. A build that was interrupted is therefore not
    current, whatever files an earlier one left. A cell the resample left
    without files for too little sky (its manifest's ``empty``) is current
    too: :func:`empty_cells` names those.
    """
    import os

    from campfire_pipeline.imaging.manifest import load_manifest
    current = set()
    for cell, token in cell_tokens(field, config, filter_name).items():
        manifest_path, sci = cell_manifest_path(field, config, filter_name,
                                                cell)
        manifest = load_manifest(manifest_path)
        if manifest is None or manifest.get('plan_token') != token:
            continue
        if manifest.get('empty'):
            current.add(cell)                  # finished, without files
            continue
        sizes = {o['filename']: o['size']
                 for o in manifest.get('outputs') or []}
        files = [sci.replace('_sci.fits', suffix)
                 for suffix in ('_sci.fits', '_err.fits', '_wht.fits')]
        if all(os.path.basename(f) in sizes and os.path.exists(f)
               and os.path.getsize(f) == sizes[os.path.basename(f)]
               for f in files):
            current.add(cell)
    return current


def empty_cells(field, config, filter_name):
    """The current cells of the field left without files for too little
    usable sky (``min_sky_boxes``, ``imaging/steps/resample.py``)."""
    from campfire_pipeline.imaging.manifest import load_manifest
    empty = set()
    for cell in current_cells(field, config, filter_name):
        manifest = load_manifest(
            cell_manifest_path(field, config, filter_name, cell)[0])
        if manifest and manifest.get('empty'):
            empty.add(cell)
    return empty


def block_report(field, config, filter_name):
    """Lines for ``status --by tile`` on a region field: its covered cells,
    how many are current, and each block with what it still needs. From the
    Level 2 index and the cells' manifests; no exposure is opened."""
    found = config_blocks(field, config, filter_name)
    current = current_cells(field, config, filter_name)
    empty = empty_cells(field, config, filter_name)
    cells = sum(len(b.cells) for b in found)
    lines = [
        f'{filter_name}: {len(field.get_l2_files(filter_name))} Level 2 '
        f'file(s), {cells} sky cell(s) with coverage ({len(current)} current'
        + (f', {len(empty)} of them empty' if empty else '')
        + f'), {len(found)} block(s)']
    if empty:
        lines.append('  empty (too little usable sky, no files): '
                     + ', '.join(sorted(empty)))
    todo = 0
    for n, b in enumerate(found, start=1):
        done = sum(1 for c in b.cells if c in current)
        if done == len(b.cells):
            lines.append(f'  {n:>4d}  {b.name}: {len(b.cells)} cell(s), all '
                         f'current')
            continue
        todo += 1
        gone = len(missing_exposures(field, b))
        lines.append(
            f'  {n:>4d}  {b.name}: {len(b.cells)} cell(s) ({done} current), '
            f'{len(b.inputs)} input(s), {len(b.compared)} exposure(s) needed'
            + (f', {gone} not processed' if gone else ''))
    lines.append(
        f'  {todo} block(s) to combine. Shard K of N of a combine takes '
        f'blocks K, K+N, ... of this list.' if todo else
        '  Every cell is current: nothing to combine.')
    return lines
