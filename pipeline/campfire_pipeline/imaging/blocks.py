"""Processing blocks: several sky cells drizzled as one array and cut apart.

A Roman detector (7.5 arcmin) is larger than a sky cell (4.4 arcmin), so it
falls on four to nine cells. Drizzled cell by cell, each detector is read and
its pixel map computed once per cell. A *block* is a rectangle of the region's
pixel grid covering several cells: each detector is read once, mapped once and
drizzled once onto it, and the cells are cut out of the result.

**A cell does not depend on its block.** Every cell and every block is a
window of one grid, its region's (``skycells.region_grid``;
``grid.TileGrid.window``), so an input pixel has the same position, bit for
bit, on any block that holds it. Three more things make the cut-out exact:

* the drizzle works out which part of an input lies on the output array
  from straight lines: the input's outline as the chords between its
  corners, and the array's edge as chords across the input. Distortion bows
  both (a WFI detector's edges by 2.6 to 4.5 detector pixels, measured on
  all eighteen), so an input that is only partly on the array loses a sliver
  along its own edges and along the array's, and which sliver depends on
  the array. So the outer :data:`EDGE` pixels of every input get no weight,
  on every block, and a block reaches :data:`PAD` pixels beyond its cells,
  which are thrown away. (Without distortion the array's outer one or two
  pixels still lack weight: an input pixel across the edge is dropped.)
* the inputs are drizzled in one order (the caller's), so every output pixel
  accumulates its inputs in the same order on any block.

With ``pixfrac = 1`` a cell cut from a block is then bit-identical to the
same cell drizzled as a block of its own; with a smaller ``pixfrac`` the
drizzle scales each input pixel about its centre, and the two agree to float
rounding (measured: 2 pixels in 779,152 differing by one part in 10^7).
``tests/test_roman_blocks.py`` holds both.

What an input *is* to a cell is defined by the result, not by the block: an
input belongs to a cell's mosaic when it put weight on at least one of the
cell's pixels.

No context image is accumulated: its bits would number the block's inputs,
not the cell's. A cell's inputs are listed in its ``INPUTS`` table and its
manifest.
"""

from dataclasses import dataclass, field as _dc_field

import numpy as np

from campfire_pipeline.common.io import log

#: Output pixels a block reaches beyond its cells (module docstring): the
#: bow of a WFI detector's edge (4.5 detector pixels, 9 of a cell's), the
#: three pixels an input pixel across the edge costs, and a margin.
PAD = 16

#: Outermost pixels of every input that get no weight (module docstring):
#: the bow of a WFI detector's edge and a margin.
EDGE = 6

#: Pixels beyond a cell within which an input is taken for it: more than the
#: FITS approximation of an exposure's footprint can be off by.
SELECT_MARGIN = 16


@dataclass(frozen=True)
class Window:
    """A named rectangle of a region's grid: ``[x0, x0 + nx) x [y0, y0 + ny)``."""
    name: str
    x0: int
    y0: int
    nx: int
    ny: int


@dataclass
class CellResult:
    """One cell cut from a block. The arrays are views of the block's."""
    window: Window
    grid: object                # the cell's TileGrid
    sci: np.ndarray
    err: np.ndarray
    wht: np.ndarray
    exptime: np.ndarray
    nexp: np.ndarray
    chips: list = _dc_field(default_factory=list)   # inputs with weight here


def cell_window(name):
    """The sky cell *name* as a :class:`Window` of its region's grid."""
    from campfire_pipeline.imaging import skycells
    _, x0, y0 = skycells.cell_origin(name)
    return Window(name, x0, y0, skycells.NXY, skycells.NXY)


def cell_sky_polygon(name, margin=SELECT_MARGIN):
    """``[(ra, dec)] * 4``: the cell's outline *margin* pixels out, for
    choosing its inputs."""
    from campfire_pipeline.imaging import skycells
    grid = skycells.cell_grid(name)
    n = skycells.NXY
    xs = np.array([-0.5 - margin, n - 0.5 + margin, n - 0.5 + margin,
                   -0.5 - margin])
    ys = np.array([-0.5 - margin, -0.5 - margin, n - 0.5 + margin,
                   n - 0.5 + margin])
    ra, dec = grid.pixel_to_world(xs, ys)
    return [(float(a), float(d)) for a, d in zip(ra, dec)]


def group_cells(names, size):
    """*names* (sky cells) in blocks of at most *size* x *size* cells: the
    cells of one region that share a square of the region's cell grid
    aligned to multiples of *size*. Cells far apart are never put in one
    block. Returns lists of names, in a fixed order."""
    from campfire_pipeline.imaging import skycells
    size = max(int(size), 1)
    blocks = {}
    for name in names:
        m = skycells.SKYCELL_RE.match(str(name))
        if not m:
            raise ValueError(f"'{name}' is not a sky cell")
        key = (m['prefix'], int(m['ix']) // size, int(m['iy']) // size)
        blocks.setdefault(key, []).append(name)
    return [sorted(blocks[k]) for k in sorted(blocks)]


def block_bounds(windows, pad=PAD):
    """``(x0, y0, nx, ny)`` of the block holding *windows*, padded."""
    x0 = min(w.x0 for w in windows) - pad
    y0 = min(w.y0 for w in windows) - pad
    x1 = max(w.x0 + w.nx for w in windows) + pad
    y1 = max(w.y0 + w.ny for w in windows) + pad
    return x0, y0, x1 - x0, y1 - y0


def block_bytes(windows, pad=PAD):
    """Bytes of the arrays :func:`drizzle_block` holds for *windows* (five
    float32 planes, one int16, and the float32 error made at the end)."""
    _, _, nx, ny = block_bounds(windows, pad)
    return nx * ny * (5 * 4 + 2 + 4)


def drizzle_block(chips, region_grid, windows, *, pixfrac=1.0,
                  kernel='square', weight_type='ivm', pad=PAD, edge=None):
    """Drizzle *chips* once onto the block holding *windows* and return a
    :class:`CellResult` per window, in the order given.

    *chips* (:class:`~campfire_pipeline.imaging.exposure.Chip`) are drizzled
    in the order given; give every block the same order (module docstring).
    *edge* (default :data:`EDGE`) is the border of each input left out.
    *region_grid* is the grid the windows are windows of. The accumulation is
    ``drizzle.drizzle_tile``'s: the weighted mean and the variance trick,
    with the exposure maps read off each input's weight.
    """
    from drizzle.resample import Drizzle

    from campfire_pipeline.imaging.drizzle import (
        _add_image_kwargs, _prepare_chip_input,
    )

    windows = list(windows)
    edge = EDGE if edge is None else int(edge)
    bx0, by0, nx, ny = block_bounds(windows, pad)
    grid = region_grid.window(bx0, by0, nx, ny)
    out_shape = (ny, nx)
    log(f"  block of {len(windows)} cell(s), {nx}x{ny} pixels: "
        f"{len(chips)} inputs")

    outsci = np.zeros(out_shape, dtype=np.float32)
    outwht = np.zeros(out_shape, dtype=np.float32)
    outvar = np.zeros(out_shape, dtype=np.float32)
    outvarw = np.zeros(out_shape, dtype=np.float32)
    outexpt = np.zeros(out_shape, dtype=np.float32)
    outnexp = np.zeros(out_shape, dtype=np.int16)
    # No fill value: the drizzle would write it over the whole block after
    # every input. Pixels without weight are set to NaN once, at the end.
    sci_drizzle = Drizzle(out_img=outsci, out_wht=outwht, kernel=kernel,
                          fillval='INDEF', disable_ctx=True)
    var_drizzle = Drizzle(out_img=outvar, out_wht=outvarw, kernel=kernel,
                          fillval='INDEF', disable_ctx=True)

    # each window as slices of the block
    slices = [(slice(w.y0 - by0, w.y0 - by0 + w.ny),
               slice(w.x0 - bx0, w.x0 - bx0 + w.nx)) for w in windows]
    used = [[] for _ in windows]
    n_chips = len(chips)
    for i, chip in enumerate(chips, start=1):
        prep = _prepare_chip_input(chip, grid, out_shape,
                                   weight_type=weight_type)
        if prep is None:
            continue
        if edge > 0:
            for name in ('weight', 'var_weight'):
                w = prep[name]
                w[:edge] = 0
                w[-edge:] = 0
                w[:, :edge] = 0
                w[:, -edge:] = 0
        common = _add_image_kwargs(prep, pixfrac)
        sly, slx = prep['sly'], prep['slx']
        wht_before = outwht[sly, slx].copy()
        sci_drizzle.add_image(data=prep['data'], **common)
        landed = outwht[sly, slx] != wht_before
        del wht_before
        outnexp[sly, slx] += landed
        outexpt[sly, slx] += landed * np.float32(prep['xposure'])
        var_drizzle.add_image(
            data=(prep['var_total'] * prep['weight']).astype(np.float32),
            **dict(common, weight_map=prep['var_weight']))
        for k, (cy, cx) in enumerate(slices):
            y0, y1 = max(cy.start, sly.start), min(cy.stop, sly.stop)
            x0, x1 = max(cx.start, slx.start), min(cx.stop, slx.stop)
            if y0 < y1 and x0 < x1 and landed[
                    y0 - sly.start:y1 - sly.start,
                    x0 - slx.start:x1 - slx.start].any():
                used[k].append(chip)
        del prep, common, landed
        if i % 25 == 0 or i == n_chips:
            log(f"  [{i}/{n_chips}] drizzled")

    outsci[outwht == 0] = np.nan
    with np.errstate(divide='ignore', invalid='ignore'):
        np.divide(outvar, outvarw, out=outvar)
        outvar[outvarw <= 0] = np.nan
        outerr = np.sqrt(outvar, out=outvar)
    del outvarw

    return [CellResult(window=w, grid=region_grid.window(w.x0, w.y0, w.nx,
                                                         w.ny),
                       sci=outsci[s], err=outerr[s], wht=outwht[s],
                       exptime=outexpt[s], nexp=outnexp[s], chips=used[k])
            for k, (w, s) in enumerate(zip(windows, slices))]


def write_cell(result, output_path, *, reduction_version, pixfrac, kernel,
               weight_type):
    """Write one cell of a block as a mosaic file
    (``mosaic_io.write_mosaic_fits``), without a context image."""
    from campfire_pipeline.imaging.mosaic_io import write_mosaic_fits

    chips = result.chips
    ratio = None
    if chips:
        ratio = float(result.grid.pixel_scale) / float(
            np.sqrt(chips[0].pixel_area_arcsec2))
    write_mosaic_fits(
        output_path, sci=result.sci, err=result.err, wht=result.wht,
        ctx=None, grid=result.grid, chips=chips,
        reduction_version=reduction_version,
        exptime=float(sum(c.exptime for c in chips)),
        pixfrac=pixfrac, kernel=kernel, weight_type=weight_type,
        n_pointings=len(chips) or None, pixel_scale_ratio=ratio,
        compress_context=False,
        exp_planes=(result.exptime, result.nexp), exp_inputs=len(chips),
        exp_used=len(chips))
