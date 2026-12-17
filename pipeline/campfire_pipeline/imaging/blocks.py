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


def _block_input(chip, grid, out_shape, weight_type, edge):
    """What the block's sums take from *chip*: ``drizzle._prepare_detector_input``
    on the block's grid with the outer *edge* pixels given no weight, as a
    dict of the arrays drizzled (:data:`_PLANES`) and a few scalars, or
    ``None`` when the chip misses the block. It depends on the chip and the
    block only, so worker processes can make it in any order."""
    from campfire_pipeline.imaging.drizzle import _prepare_detector_input

    prep = _prepare_detector_input(chip, grid, out_shape, weight_type=weight_type)
    if prep is None:
        return None
    if edge > 0:
        for name in ('weight', 'var_weight'):
            w = prep[name]
            w[:edge] = 0
            w[-edge:] = 0
            w[:, :edge] = 0
            w[:, -edge:] = 0
    out = {k: prep[k] for k in ('data', 'weight', 'var_weight', 'pixmap',
                                'exptime', 'xposure', 'xmin', 'xmax', 'ymin',
                                'ymax', 'sly', 'slx')}
    out['var_data'] = (prep['var_total'] * prep['weight']).astype(np.float32)
    return out


class _Accumulator:
    """The running sums of one array of a region's grid: science and
    variance drizzles, the exposure maps, and which inputs put weight on
    each of its windows (*slices* of the array). One implementation for the
    serial and the parallel drizzle: an input is added in the same way."""

    def __init__(self, shape, slices, kernel, pixfrac, arrays=None):
        from drizzle.resample import Drizzle

        # Sums taken up again (*arrays*) are given a running exposure time:
        # the drizzle only counts it, but asks for one above zero when the
        # weights it is handed are not empty.
        exptime = 0.0 if arrays is None else 1.0
        if arrays is None:
            arrays = [np.zeros(shape, dtype=t) for _, t in _SUMS]
        (self.sci, self.wht, self.var, self.varw, self.expt,
         self.nexp) = arrays
        # No fill value: the drizzle would write it over the whole array
        # after every input. Pixels without weight are set to NaN once, at
        # the end.
        self._sci = Drizzle(out_img=self.sci, out_wht=self.wht, kernel=kernel,
                            fillval='INDEF', disable_ctx=True, exptime=exptime)
        self._var = Drizzle(out_img=self.var, out_wht=self.varw,
                            kernel=kernel, fillval='INDEF', disable_ctx=True,
                            exptime=exptime)
        self.pixfrac = pixfrac
        self.slices = slices
        self.used = [[] for _ in slices]

    def add(self, prep, tag, part=None):
        """Add one input (:func:`_block_input`); *tag* goes on the list of
        every window it put weight on. The science sums (with the exposure
        maps and the lists) and the variance sums share nothing, so *part*
        (``'sci'`` or ``'var'``) adds one of them alone."""
        from campfire_pipeline.imaging.drizzle import _add_image_kwargs

        common = _add_image_kwargs(prep, self.pixfrac)
        if part != 'sci':
            self._var.add_image(data=prep['var_data'],
                                **dict(common, weight_map=prep['var_weight']))
        if part == 'var':
            return
        sly, slx = prep['sly'], prep['slx']
        wht_before = self.wht[sly, slx].copy()
        self._sci.add_image(data=prep['data'], **common)
        landed = self.wht[sly, slx] != wht_before
        del wht_before
        self.nexp[sly, slx] += landed
        self.expt[sly, slx] += landed * np.float32(prep['xposure'])
        for k, (cy, cx) in enumerate(self.slices):
            y0, y1 = max(cy.start, sly.start), min(cy.stop, sly.stop)
            x0, x1 = max(cx.start, slx.start), min(cx.stop, slx.stop)
            if y0 < y1 and x0 < x1 and landed[
                    y0 - sly.start:y1 - sly.start,
                    x0 - slx.start:x1 - slx.start].any():
                self.used[k].append(tag)

    def finish(self):
        """NaN where nothing landed and the error from the variance sums,
        in place. Returns ``(sci, err, wht, exptime, nexp)``."""
        self.sci[self.wht == 0] = np.nan
        with np.errstate(divide='ignore', invalid='ignore'):
            np.divide(self.var, self.varw, out=self.var)
            self.var[self.varw <= 0] = np.nan
            err = np.sqrt(self.var, out=self.var)
        return self.sci, err, self.wht, self.expt, self.nexp


#: The planes of an :class:`_Accumulator`, in its order.
_SUMS = (('sci', np.float32), ('wht', np.float32), ('var', np.float32),
         ('varw', np.float32), ('expt', np.float32), ('nexp', np.int16))
#: The arrays of a :func:`_block_input`: name, type, values per pixel.
_PLANES = (('data', np.float32, 1), ('weight', np.float32, 1),
           ('var_data', np.float32, 1), ('var_weight', np.float32, 1),
           ('pixmap', np.float64, 2))


def _slices(windows, x0, y0):
    """Each window as slices of the array starting at ``(x0, y0)``."""
    return [(slice(w.y0 - y0, w.y0 - y0 + w.ny),
             slice(w.x0 - x0, w.x0 - x0 + w.nx)) for w in windows]


def _results(windows, slices, region_grid, planes, used):
    sci, err, wht, expt, nexp = planes
    return [CellResult(window=w, grid=region_grid.window(w.x0, w.y0, w.nx,
                                                         w.ny),
                       sci=sci[s], err=err[s], wht=wht[s], exptime=expt[s],
                       nexp=nexp[s], chips=used[k])
            for k, (w, s) in enumerate(zip(windows, slices))]


def drizzle_block(chips, region_grid, windows, *, pixfrac=1.0,
                  kernel='square', weight_type='ivm', pad=PAD, edge=None,
                  processes=1):
    """Drizzle *chips* once onto the block holding *windows* and return a
    :class:`CellResult` per window, in the order given.

    *chips* (:class:`~campfire_pipeline.imaging.exposure.Detector`) are drizzled
    in the order given; give every block the same order (module docstring).
    *edge* (default :data:`EDGE`) is the border of each input left out.
    *region_grid* is the grid the windows are windows of. The accumulation is
    ``drizzle.drizzle_tile``'s: the weighted mean and the variance trick,
    with the exposure maps read off each input's weight.

    With *processes* above one, and more chips than that, the work is
    shared out (:func:`_drizzle_block_parallel`); the cells are the same,
    bit for bit.
    """
    windows = list(windows)
    edge = EDGE if edge is None else int(edge)
    if processes and int(processes) > 1 and len(chips) > int(processes):
        if _shared_room(windows, chips, int(processes), pad):
            return _drizzle_block_parallel(
                chips, region_grid, windows, pixfrac=pixfrac, kernel=kernel,
                weight_type=weight_type, pad=pad, edge=edge,
                processes=int(processes))
        log("  not enough shared memory (/dev/shm) for a parallel drizzle "
            "of this block; drizzling it in this process")
    bx0, by0, nx, ny = block_bounds(windows, pad)
    grid = region_grid.window(bx0, by0, nx, ny)
    out_shape = (ny, nx)
    log(f"  block of {len(windows)} cell(s), {nx}x{ny} pixels: "
        f"{len(chips)} inputs")
    slices = _slices(windows, bx0, by0)
    acc = _Accumulator(out_shape, slices, kernel, pixfrac)
    n_chips = len(chips)
    for i, chip in enumerate(chips, start=1):
        prep = _block_input(chip, grid, out_shape, weight_type, edge)
        if prep is not None:
            acc.add(prep, chip)
        del prep
        if i % 25 == 0 or i == n_chips:
            log(f"  [{i}/{n_chips}] drizzled")
    return _results(windows, slices, region_grid, acc.finish(), acc.used)


# --- the same drizzle on several processes ----------------------------------
#
# Of the 15 s an input costs, half is its pixel map (the detector's
# distortion model at 16.7 million pixels) and most of the rest the two
# drizzles; reading it is little. Neither half can be reordered freely:
# an output pixel's sums depend on the order its inputs arrive in.
#
# * The pixel map and the weights of an input depend on nothing else, so
#   worker processes make them (:func:`_block_input`), a batch at a time,
#   into shared memory.
# * The sums are split by cell. A cell is a block of its own, with its own
#   pad, and takes each batch's inputs in the caller's order: by the module
#   docstring it is what the whole block would give. A cell's pixel map is
#   the block's less an integer, the subtraction ``grid.TileGrid`` windows
#   rest on. A cell's science and variance sums share nothing and are
#   added apart. (Whole rows of cells were tried first: the busiest row
#   held everything up.)
#
# One batch is drizzled while the next is prepared, so a block runs twice
# *processes* workers. Shared memory holds the cells' sums and two batches
# of inputs (0.5 GB each).

def _rows(windows):
    """*windows* as the arrays summed apart: one each."""
    return [[w] for w in windows]


def _sum_bytes(shape):
    return int(shape[0]) * int(shape[1]) * sum(
        np.dtype(t).itemsize for _, t in _SUMS)


def _input_bytes(shape):
    return int(shape[0]) * int(shape[1]) * sum(
        np.dtype(t).itemsize * n for _, t, n in _PLANES)


def _shared_room(windows, chips, processes, pad):
    """Whether shared memory has room for a parallel drizzle of the block
    (only Linux says: ``/dev/shm``, where a full one kills the process)."""
    import os
    import shutil
    if not os.path.isdir('/dev/shm'):
        return True
    need = sum(_sum_bytes(block_bounds(row, pad)[3:1:-1])
               for row in _rows(windows))
    need += 2 * processes * _input_bytes(chips[0].shape)
    return shutil.disk_usage('/dev/shm').free > 1.25 * need


def _views(buf, shape, planes):
    """The arrays of *planes* ``(name, type, values per pixel)`` laid end to
    end in *buf*, each of *shape*."""
    out, offset = {}, 0
    for name, dtype, n in planes:
        full = tuple(shape) + ((n,) if n > 1 else ())
        out[name] = np.ndarray(full, dtype=dtype, buffer=buf, offset=offset)
        offset += out[name].nbytes
    return out


def _close(shm):
    try:
        shm.close()
    except BufferError:         # a view is still alive: freed with it
        pass


def _share_input(chip, grid, out_shape, weight_type, edge):
    """Worker: :func:`_block_input` of *chip*, its arrays in a new shared
    memory block. Returns the scalars and the block's name, or ``None``."""
    from multiprocessing.shared_memory import SharedMemory

    prep = _block_input(chip, grid, out_shape, weight_type, edge)
    if prep is None:
        return None
    shape = prep['data'].shape
    shm = SharedMemory(create=True, size=_input_bytes(shape))
    views = _views(shm.buf, shape, _PLANES)
    for name, _, _ in _PLANES:
        views[name][...] = prep[name]
    meta = {k: v for k, v in prep.items() if k not in views}
    meta.update(name=shm.name, shape=shape)
    del views
    _close(shm)
    return meta


def _add_to_row(row, inputs, pixfrac, kernel, part):
    """Worker: add *inputs* ``[(index, meta)]``, in that order, to the sums
    of one array of the block (*row*: a cell and its pad), the science or
    the variance *part* of them (``_Accumulator.add``). Returns its ``used``
    lists (indices; the science part's)."""
    from multiprocessing.shared_memory import SharedMemory

    ny, nx = shape = row['shape']
    dx, dy = row['offset']              # of the row's array in the block's
    shm = SharedMemory(name=row['name'])
    try:
        sums = _views(shm.buf, shape, [(n, t, 1) for n, t in _SUMS])
        acc = _Accumulator(shape, row['slices'], kernel, pixfrac,
                           arrays=[sums[n] for n, _ in _SUMS])
        del sums
        for index, meta in inputs:
            sly, slx = meta['sly'], meta['slx']
            if (sly.stop <= dy or sly.start >= dy + ny
                    or slx.stop <= dx or slx.start >= dx + nx):
                continue
            block = SharedMemory(name=meta['name'])
            try:
                prep = dict(meta, **_views(block.buf, meta['shape'], _PLANES))
                prep['pixmap'] = prep['pixmap'] - np.array([float(dx),
                                                            float(dy)])
                # where its weight may land here: the part of its box on
                # the block that is on this array (what lands here landed
                # there). The box only bounds the search for it.
                prep['sly'] = slice(max(sly.start - dy, 0),
                                    min(sly.stop - dy, ny))
                prep['slx'] = slice(max(slx.start - dx, 0),
                                    min(slx.stop - dx, nx))
                acc.add(prep, index, part=part)
                del prep
            finally:
                _close(block)
        used = acc.used
        del acc
    finally:
        _close(shm)
    return used


def _unlink(name):
    from multiprocessing.shared_memory import SharedMemory
    try:
        shm = SharedMemory(name=name)
    except FileNotFoundError:
        return
    _close(shm)
    shm.unlink()


def _drizzle_block_parallel(chips, region_grid, windows, *, pixfrac, kernel,
                            weight_type, pad, edge, processes):
    """:func:`drizzle_block` on worker processes (the comment above)."""
    import multiprocessing
    import time
    from concurrent.futures import ProcessPoolExecutor
    from multiprocessing.shared_memory import SharedMemory

    bx0, by0, nx, ny = block_bounds(windows, pad)
    grid = region_grid.window(bx0, by0, nx, ny)
    out_shape = (ny, nx)
    rows = []
    for members in _rows(windows):
        rx0, ry0, rnx, rny = block_bounds(members, pad)
        rows.append({'windows': members, 'shape': (rny, rnx),
                     'offset': (rx0 - bx0, ry0 - by0),
                     'slices': _slices(members, rx0, ry0)})
    log(f"  block of {len(windows)} cell(s), {nx}x{ny} pixels: "
        f"{len(chips)} inputs, prepared on {processes} processes and "
        f"drizzled cell by cell on {min(2 * len(rows), processes)}")
    context = multiprocessing.get_context('spawn')
    held, live = [], set()              # shared blocks: the rows', inputs'
    used = [[[] for _ in row['windows']] for row in rows]
    n_chips = len(chips)
    batches = [list(range(i, min(i + processes, n_chips)))
               for i in range(0, n_chips, processes)]
    try:
        for row in rows:
            shm = SharedMemory(create=True, size=_sum_bytes(row['shape']))
            held.append(shm)            # zero-filled by the system
            row['name'] = shm.name
        specs = [{k: row[k] for k in ('name', 'shape', 'offset', 'slices')}
                 for row in rows]
        with ProcessPoolExecutor(processes, mp_context=context) as makers, \
                ProcessPoolExecutor(min(2 * len(rows), processes),
                                    mp_context=context) as adders:

            def prepare(batch):
                return [makers.submit(_share_input, chips[i], grid,
                                      out_shape, weight_type, edge)
                        for i in batch]

            try:
                coming = prepare(batches[0])
                waited = [0.0, 0.0]     # for the inputs, for the cells
                for b, batch in enumerate(batches):
                    t0 = time.perf_counter()
                    inputs = []
                    for i, future in zip(batch, coming):
                        meta = future.result()
                        if meta is not None:
                            live.add(meta['name'])
                            inputs.append((i, meta))
                    # the next batch is prepared while this one is drizzled
                    coming = (prepare(batches[b + 1])
                              if b + 1 < len(batches) else [])
                    t1 = time.perf_counter()
                    adding = [(adders.submit(_add_to_row, spec, inputs,
                                             pixfrac, kernel, 'sci'),
                               adders.submit(_add_to_row, spec, inputs,
                                             pixfrac, kernel, 'var'))
                              for spec in specs]
                    for r, (sci, var) in enumerate(adding):
                        for k, indices in enumerate(sci.result()):
                            used[r][k].extend(indices)
                        var.result()
                    for _, meta in inputs:
                        _unlink(meta['name'])
                        live.discard(meta['name'])
                    waited[0] += t1 - t0
                    waited[1] += time.perf_counter() - t1
                    if (b + 1) % 4 == 0 or b + 1 == len(batches):
                        log(f"  [{batch[-1] + 1}/{n_chips}] drizzled (waited "
                            f"{waited[0]:.0f} s for inputs, {waited[1]:.0f} "
                            f"s for the cells)")
            finally:
                # inputs prepared for a batch that was never drizzled
                for future in coming:
                    try:
                        meta = future.result()
                    except Exception:  # noqa: BLE001 — the first error stands
                        continue
                    if meta is not None:
                        live.add(meta['name'])
        # each cell's sums, out of shared memory
        results = {}
        for r, (row, shm) in enumerate(zip(rows, held)):
            sums = _views(shm.buf, row['shape'], [(n, t, 1) for n, t in _SUMS])
            acc = _Accumulator(row['shape'], row['slices'], kernel, pixfrac,
                               arrays=[sums[n].copy() for n, _ in _SUMS])
            del sums
            _close(shm)
            shm.unlink()
            held[r] = None
            cells = _results(row['windows'], row['slices'], region_grid,
                             acc.finish(),
                             [[chips[i] for i in idx] for idx in used[r]])
            results.update({c.window.name: c for c in cells})
        return [results[w.name] for w in windows]
    finally:
        for shm in held:
            if shm is not None:
                _close(shm)
                shm.unlink()
        for name in live:
            _unlink(name)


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
