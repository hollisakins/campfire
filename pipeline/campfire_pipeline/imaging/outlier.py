"""Outlier detection on chips (``imaging/exposure.py``).

Given the chips of a visit and of what overlaps it, one filter, aligned to
one frame, find the pixels of the visit that disagree with the rest of the
stack: cosmic rays the ramp fit did not reject, residual trails, persistence
that moves with the dither.

This is the outlier pass of an instrument that reads its exposures through an
exposure adapter (Roman WFI). It is written against
:class:`~campfire_pipeline.imaging.exposure.Chip` and needs no instrument's
file layout. NIRCam and MIRI keep their own pass (``nircam/outlier_detect.py``,
on JWST datamodels), which hands over to :func:`flag_visit_chips` when its
inputs are chips; both end in the same ``stcal`` test and write the same
``OUT`` plane of the combine flag files. Where this one differs from
NIRCam's: the grid is north-up; the error handed to the test is the chip's
noise model at the blotted value, not the exposure's own ``ERR`` (which
includes the Poisson noise of the cosmic ray being tested); and the median
gives way to the minimum where two or three chips overlap (below).

The background term of that model is the chip's stated background variance
scaled to the scatter measured on the chip itself (:func:`noise_scale`), so
``snr`` counts the same sigma for every instrument. A stated variance need
not be the pixel-to-pixel scatter: NIRCam's read-noise variance, rescaled
from block sums by the background step, ran 12% (F444W) and 22% (F200W)
above it on RXCJ2211, where ``ERR`` matched it to 3%.

A pass can also grow its large flagged regions over the wings the test left
(``grow``; ``steps/outlier.py:grow_outlier_regions``), on each chip after
its test.

1. **Single drizzles.** Each chip is drizzled by itself onto one north-up grid
   at about the native pixel scale (:func:`stack_grid`), in the surface
   brightness the adapter hands over (background already removed).
2. **Median.** The per-pixel median over the chips that cover a grid pixel.
   Where only two or three chips overlap, the median is not robust (with two it
   is the mean), so there the **minimum** is taken instead whenever the median
   exceeds it by more than ``minmed_nsigma`` times the noise expected for the
   minimum value: AstroDrizzle's ``minmed`` rule, including its second, lower
   threshold for the neighbors of pixels where the minimum was taken.
3. **Blot.** The median is interpolated back onto each chip's own pixels.
4. **Test.** A pixel is an outlier when::

       |pixel - blot| > scale * gradient(blot) + snr * sigma

   ``gradient`` is the largest difference between the blotted value and its
   four neighbors: it allows for what a small misregistration or a change of
   sampling does to a steep source, and is what keeps stellar cores from being
   flagged. ``sigma`` is the noise *expected* for the blotted value, the chip's
   background variance plus a source term proportional to the model (not to
   the pixel's own, possibly contaminated, value). The test runs twice: with
   ``snr[0]`` / ``scale[0]`` everywhere, then with the lower ``snr[1]`` /
   ``scale[1]`` on the pixels next to those the first pass found. It is
   ``stcal``'s ``flag_resampled_crs``, the routine the JWST pipeline runs.

A pixel is tested only where at least ``min_contributors`` chips went into the
median. Where a chip stands alone the median is the chip itself and nothing can
be said.

Two passes run these steps:

- :func:`flag_visit_chips` (``scope = "visit"``, NIRCam's shape): a visit in
  groups of chips that lie on top of each other (one detector's dithers), each
  group on a grid covering its chips, with every chip that can reach the group
  drizzled onto it. The full-grid arrays are held in memory.
- :func:`flag_chips_once` (``scope = "filter"``, Roman's default): every chip
  drizzled once onto one grid covering all of them, one median, every target
  chip blotted from it. A Roman detector is larger than a sky cell, so in the
  per-visit pass every chip near a cell reaches every group and is drizzled
  tens of times; here once. The full-grid arrays are memory-mapped files.

- :func:`flag_chips_block` (``scope = "block"``, Roman's default): the one
  pass, on a window of the projection region's own grid at the detector's
  scale (``skycells.region_grid(prefix, binning=2)``; a pixel is 2 x 2 of a
  sky cell's), covering only the chips to flag. A survey cannot be one grid
  (a region is 105,000 pixels across at this scale), and what a block of it
  finds must not depend on how it was cut into blocks. So every chip is
  drizzled by itself onto a window of that grid holding it whole (the
  drizzle is never asked to clip it, see ``imaging/blocks.py``), a chip is
  read without its own earlier outlier flags, and its flags replace what the
  file held. A chip's flags then follow from the chip and the chips that
  overlap it, and from nothing else.

Either way the flags are whole-chip and go to the filter's flag files, shared
by every tile. The single drizzles are kept on disk in a private directory (one
array per chip, its footprint only) and read back block by block for the
median; the blot works on a crop of the median around each chip.
"""

import os
import shutil
import tempfile
import warnings

import numpy as np

from campfire_pipeline.common.io import log

# A single drizzle's pixel enters the median only if its weight is at least
# this fraction of the chip's typical weight: an output pixel fed mostly by bad
# input pixels is not a fair sample of the sky (jwst.outlier_detection's
# ``maskpt``).
_MASKPT = 0.7


def stack_grid(chips, pixel_scale=None, pad=8):
    """North-up :class:`~campfire_pipeline.imaging.grid.TileGrid` covering all
    of ``chips`` at ``pixel_scale`` arcsec (default: their native scale)."""
    from campfire_pipeline.imaging.grid import TileGrid

    scale = float(pixel_scale or np.sqrt(np.median(
        [c.pixel_area_arcsec2 for c in chips])))
    ras, decs = [], []
    t = np.linspace(0.0, 1.0, 9)
    for c in chips:
        ny, nx = c.shape
        xs = np.concatenate([t * (nx - 1), np.full(9, nx - 1.0),
                             t * (nx - 1), np.zeros(9)])
        ys = np.concatenate([np.zeros(9), t * (ny - 1),
                             np.full(9, ny - 1.0), t * (ny - 1)])
        ra, dec = c.pixel_to_world(xs, ys)
        ras.append(np.asarray(ra, float))
        decs.append(np.asarray(dec, float))
    ras, decs = np.concatenate(ras), np.concatenate(decs)
    ras = (ras - ras[0] + 180.0) % 360.0 - 180.0 + ras[0]     # no jump at RA 0
    crval = (float(0.5 * (ras.min() + ras.max())) % 360.0,
             float(0.5 * (decs.min() + decs.max())))
    probe = TileGrid(crval=crval, crpix=(0.0, 0.0), shape=(1, 1), rotation=0.0,
                     pixel_scale=scale)
    x, y = probe.world_to_pixel(ras, decs)
    x0, y0 = np.floor(x.min()) - pad, np.floor(y.min()) - pad
    nx = int(np.ceil(x.max()) - x0) + pad + 1
    ny = int(np.ceil(y.max()) - y0) + pad + 1
    return TileGrid(crval=crval, crpix=(float(-x0), float(-y0)), shape=(nx, ny),
                    rotation=0.0, pixel_scale=scale)


# Cosmic rays and other transients cover a few percent of an exposure at most.
# Far more than that is not transients: the exposure differs from the ones it
# is compared with over an area (scattered light, a lost guide star, a
# background that was not removed, a wrong WCS). The flags are written all the
# same, since no exposure is dropped on a number; the step says so, and a
# person decides.
SUSPECT_FLAGGED_FRACTION = 0.10


def warn_if_suspect(step, name, fraction, log):
    """Log a warning when ``step`` flagged an implausible share of an exposure.

    Returns whether it warned. ``log`` is the caller's log function.
    """
    if not fraction > SUSPECT_FLAGGED_FRACTION:
        return False
    log(f'{step}: WARNING: {100 * fraction:.0f}% of {name} was flagged. Transients '
        f'cover a few percent at most, so this exposure differs from the ones it '
        f'was compared with over an area (scattered light, a lost guide star, a '
        f'background that was not removed). The flagged part is left out of the '
        f'mosaic and the rest of the exposure goes in. Look at its preview; '
        f'reject the exposure in review if it should not be used.')
    return True


def noise_scale(data, var_bg, good, least=2000):
    """The chip's measured sky scatter over the scatter its background
    variance states.

    Measured on the differences of neighboring pixels, each over its stated
    sigma: a difference removes the sky's slow structure and most of a
    source, and the median absolute deviation leaves out the rest. 1.0 when
    fewer than ``least`` pairs of usable pixels are left.
    """
    with np.errstate(invalid='ignore', divide='ignore'):
        z = np.where(good & (var_bg > 0), data / np.sqrt(var_bg), np.nan)
    pairs = np.concatenate([(z[:, 1:] - z[:, :-1]).ravel(),
                            (z[1:] - z[:-1]).ravel()])
    pairs = pairs[np.isfinite(pairs)]
    if pairs.size < int(least):
        return 1.0
    spread = 1.4826 * np.median(np.abs(pairs - np.median(pairs)))
    scale = float(spread / np.sqrt(2.0))
    return scale if np.isfinite(scale) and scale > 0 else 1.0


def _noise_terms(prep):
    """Background variance per pixel, the source term's coefficient, and the
    factor the stated background sigma was scaled by.

    From what the drizzle preparation returns for a chip: ``weight`` is the
    inverse background variance (zero where the pixel is unusable) and
    ``var_total`` the full variance. The background variance returned is the
    stated one brought to the chip's measured scatter (:func:`noise_scale`).
    The source term is modelled as ``coefficient * flux``; the coefficient is
    the median of (variance above the stated background) / flux over the
    chip's bright pixels, and 0 when the chip has too few of them to say.
    """
    weight = prep['weight']
    good = weight > 0
    var_bg = np.zeros(weight.shape, dtype=np.float32)
    np.divide(1.0, weight, out=var_bg, where=good)
    data = prep['data']
    excess = prep['var_total'] - var_bg
    with np.errstate(invalid='ignore'):
        bright = good & np.isfinite(data) & (data > 10.0 * np.sqrt(var_bg)) \
            & np.isfinite(excess) & (excess > 0)
    coefficient = float(np.median(excess[bright] / data[bright])) \
        if bright.sum() >= 50 else 0.0
    factor = noise_scale(data, var_bg, good)
    var_bg *= np.float32(factor * factor)
    return good, var_bg, coefficient, factor


def _blot(image, pixmap, in_shape, interp):
    from drizzle.resample import blot_image

    # surface brightness in, surface brightness out: no intensity scaling
    return blot_image(
        np.ascontiguousarray(image, dtype=np.float32), pixmap=pixmap,
        output_pixel_shape=(int(in_shape[1]), int(in_shape[0])),
        iscale=1.0, interp=interp)


# --- the stages of one pass ---------------------------------------------------

def _world_to_pixel(chip, ra, dec, iterations=6):
    """Pixel positions of sky positions on ``chip``, from ``pixel_to_world``
    alone (Newton steps with a numerical Jacobian, started at the chip center).

    The chip interface only maps pixels to the sky. Detector distortion is
    smooth, so the steps converge to well under a hundredth of a pixel for a
    position on or near the chip; a position far off the chip comes back far
    off the chip, which is all a caller needs to discard it.
    """
    ra = np.atleast_1d(np.asarray(ra, float))
    dec = np.atleast_1d(np.asarray(dec, float))
    ny, nx = chip.shape
    x = np.full(ra.shape, 0.5 * (nx - 1))
    y = np.full(ra.shape, 0.5 * (ny - 1))
    cosd = np.cos(np.radians(dec))
    limit = 4.0 * max(nx, ny)

    def sky(px, py):
        a, d = chip.pixel_to_world(px, py)
        return np.asarray(a, float), np.asarray(d, float)

    for _ in range(int(iterations)):
        a0, d0 = sky(x, y)
        ax, dx_ = sky(x + 1.0, y)
        ay, dy_ = sky(x, y + 1.0)
        wrap = lambda v: (v + 180.0) % 360.0 - 180.0     # noqa: E731
        # offsets on the sky in degrees, east and north
        j11, j21 = wrap(ax - a0) * cosd, dx_ - d0        # d(east, north) / dx
        j12, j22 = wrap(ay - a0) * cosd, dy_ - d0        # d(east, north) / dy
        e, n = wrap(ra - a0) * cosd, dec - d0
        det = j11 * j22 - j12 * j21
        with np.errstate(divide='ignore', invalid='ignore'):
            step_x = (e * j22 - n * j12) / det
            step_y = (n * j11 - e * j21) / det
        x = np.clip(x + np.nan_to_num(step_x), -limit, limit)
        y = np.clip(y + np.nan_to_num(step_y), -limit, limit)
    return x, y


def star_protection(chips, stars, epochs, *, radius=0.4, min_motion=0.15,
                    circles_for=None):
    """The circles around stars that moved between the exposures, which the
    test leaves alone.

    The comparison assumes the sky is the same in every exposure. A star with
    a proper motion breaks that when the exposures are years apart: its core
    sits at a different place in the later ones, the median follows the
    majority, and the test removes the core from the rest. Those pixels are
    real signal, and the star comes out too faint.

    ``stars`` is a reference catalog with ``RA``, ``DEC``, ``pmra``, ``pmdec``
    (mas/yr) and ``ref_epoch`` (Julian year); rows without a finite proper
    motion are ignored. ``epochs`` maps ``chip.key`` to the exposure date
    (MJD). A star is protected when, between the earliest and the latest
    exposure that contains it, it moved by at least ``min_motion`` native
    pixels. It is then protected in every exposure that contains it, inside a
    circle of ``radius`` arcsec around its position on that exposure's date.
    The motion is the only gate: exposures taken within days protect nothing.

    Returns ``(circles, info)``: ``circles`` is ``{chip.key: (x, y, r)}``,
    the centers and the radius in the chip's pixels, for the chips that have
    any (:func:`protection_mask` draws them); ``info`` counts the stars with
    a proper motion on the chips and the stars protected. ``circles_for``
    limits the circles to those chip keys; every chip still counts for where
    and when a star was seen.

    Measured on HST only (``protect_radius`` 0.4 arcsec on WFC3/IR, 0.5 on
    ACS/WFC, ``protect_min_motion`` 0.15 native pixel). It protects a star's
    core, not its diffraction spikes.
    """
    from campfire_pipeline.imaging.refcat.io import has_proper_motion
    from campfire_pipeline.imaging.refcat.motion import (_float_col,
                                                         propagate_to_epoch)

    chips = list(chips)
    wanted = None if circles_for is None else set(circles_for)
    circles = {}
    info = {'n_stars': 0, 'n_protected': 0,
            'radius': float(radius), 'min_motion': float(min_motion)}
    if not chips or stars is None or len(stars) == 0 \
            or not has_proper_motion(stars):
        return circles, info
    pmra, pmdec = _float_col(stars, 'pmra'), _float_col(stars, 'pmdec')
    moving = np.isfinite(pmra) & np.isfinite(pmdec) \
        & np.isfinite(_float_col(stars, 'ref_epoch'))
    if not moving.any():
        return circles, info
    stars = stars[moving]
    speed = np.hypot(pmra[moving], pmdec[moving]) / 1000.0      # arcsec / yr
    scale = float(np.sqrt(np.median([c.pixel_area_arcsec2 for c in chips])))
    dates = [float(epochs[c.key]) for c in chips]
    if speed.max() * (max(dates) - min(dates)) / 365.25 \
            < float(min_motion) * scale:
        return circles, info       # no star can have moved far enough

    at_epoch = {}
    positions = {}                 # chip.key -> (x, y, near the chip)
    first = np.full(len(stars), np.inf)
    last = np.full(len(stars), -np.inf)
    for c, mjd in zip(chips, dates):
        if mjd not in at_epoch:
            moved = propagate_to_epoch(stars, mjd)
            at_epoch[mjd] = (_float_col(moved, 'RA'), _float_col(moved, 'DEC'))
        x, y = _world_to_pixel(c, *at_epoch[mjd])
        ny, nx = c.shape
        native = float(np.sqrt(c.pixel_area_arcsec2))
        pad = float(radius) / native + 1.0
        close = (x > -pad) & (x < nx + pad) & (y > -pad) & (y < ny + pad)
        if close.any():
            # a position far off a distorted chip can land anywhere; keep
            # only those that map back to the star (0.1 native pixel)
            ra, dec = at_epoch[mjd]
            back_ra, back_dec = c.pixel_to_world(x[close], y[close])
            miss = np.hypot(
                ((np.asarray(back_ra, float) - ra[close] + 180.0) % 360.0 - 180.0)
                * np.cos(np.radians(dec[close])),
                np.asarray(back_dec, float) - dec[close]) * 3600.0
            close[np.nonzero(close)[0][~(miss < 0.1 * native)]] = False
        on = close & (x > -0.5) & (x < nx - 0.5) & (y > -0.5) & (y < ny - 0.5)
        positions[c.key] = (x, y, close)
        first[on] = np.minimum(first[on], mjd)
        last[on] = np.maximum(last[on], mjd)
    seen = np.isfinite(first)
    info['n_stars'] = int(seen.sum())
    span = np.where(seen, last - first, 0.0) / 365.25           # years
    protect = seen & (speed * span >= float(min_motion) * scale)
    info['n_protected'] = int(protect.sum())
    if not protect.any():
        return circles, info

    for c in chips:
        if wanted is not None and c.key not in wanted:
            continue
        x, y, close = positions[c.key]
        r = float(radius) / float(np.sqrt(c.pixel_area_arcsec2))
        ny, nx = c.shape
        near = protect & close & (x > -r) & (x < nx + r) & (y > -r) & (y < ny + r)
        if near.any():
            circles[c.key] = (x[near].copy(), y[near].copy(), r)
    return circles, info


def protection_mask(shape, circles):
    """The pixels of a chip of *shape* inside *circles* (``(x, y, r)`` of
    :func:`star_protection`)."""
    ny, nx = shape
    mask = np.zeros((ny, nx), dtype=bool)
    xs, ys, r = circles
    for a, b in zip(xs, ys):
        x0, x1 = max(int(np.floor(a - r)), 0), min(int(np.ceil(a + r)) + 1, nx)
        y0, y1 = max(int(np.floor(b - r)), 0), min(int(np.ceil(b + r)) + 1, ny)
        if x1 <= x0 or y1 <= y0:
            continue
        yy, xx = np.mgrid[y0:y1, x0:x1]
        mask[y0:y1, x0:x1] |= np.hypot(xx - a, yy - b) <= r
    return mask


def _drizzle_single(chip, grid, out_shape, path, pixfrac, kernel, maskpt):
    """Drizzle one chip onto the grid by itself and save its footprint at
    ``path``. Returns ``(path, sly, slx, background variance, source
    coefficient)``, or None when the chip misses the grid. A module-level
    function, so a worker process can run it."""
    from campfire_pipeline.imaging.drizzle import drizzle_tile_singles

    drizzled = list(drizzle_tile_singles(
        [chip], grid, out_shape, pixfrac=pixfrac, kernel=kernel,
        weight_type='ivm'))
    if not drizzled:
        return None
    sci, wht, prep = drizzled[0]
    good, var_bg, coefficient, _ = _noise_terms(prep)
    positive = wht[wht > 0]
    if positive.size:
        sci = np.where(
            (wht > 0) & (wht >= float(maskpt) * np.median(positive)),
            sci, np.nan)
    np.save(path, sci.astype(np.float32))
    level = float(np.median(var_bg[good])) if good.any() else np.inf
    return (path, prep['sly'], prep['slx'], level, coefficient)


def _work_root(default):
    """Where a pass makes its temporary directory: ``$CAMPFIRE_SCRATCH/tmp``
    when it is set, otherwise *default*."""
    from campfire_layout import scratch_work_dir
    scratch = scratch_work_dir()
    if scratch is None:
        return default
    os.makedirs(scratch, exist_ok=True)
    return str(scratch)


def _pool(processes, n):
    """A process pool for ``n`` jobs, or None to run them here."""
    if processes is None or processes <= 1 or n <= 1:
        return None
    import multiprocessing
    from concurrent.futures import ProcessPoolExecutor

    # spawn: a forked child would inherit the parent's threads and locks
    return ProcessPoolExecutor(min(int(processes), n),
                               mp_context=multiprocessing.get_context('spawn'))


def _drizzle_singles(chips, grid, out_shape, tmp, *, required, pixfrac,
                     kernel, maskpt, processes=1):
    """Every chip's single drizzle, on disk: the list of what
    :func:`_drizzle_single` returns, for the chips that land on the grid.
    A chip in ``required`` (keys) that misses the grid is an error."""
    jobs = [(chip, os.path.join(tmp, f'{i:05d}.npy'))
            for i, chip in enumerate(chips)]
    pool = _pool(processes, len(jobs))
    if pool is None:
        results = [_drizzle_single(chip, grid, out_shape, path, pixfrac,
                                   kernel, maskpt) for chip, path in jobs]
    else:
        with pool:
            futures = [pool.submit(_drizzle_single, chip, grid, out_shape,
                                   path, pixfrac, kernel, maskpt)
                       for chip, path in jobs]
            results = [f.result() for f in futures]
    singles = []
    for (chip, _), result in zip(jobs, results):
        if result is None:
            if chip.key in required:
                raise RuntimeError(
                    f'outlier: {chip.key} did not land on the stack grid')
            continue
        singles.append(result)
    return singles


#: The most a median thread stacks at once (:func:`_median_block`).
_STACK_BYTES = 2 ** 30


def _nanmedian(stack):
    """``np.nanmedian(stack, axis=0)``, bit for bit, by sorting each pixel's
    values (NaN sorts last) and averaging the middle two. ``np.nanmedian``
    calls a Python function per pixel: on a 3,661-chip stack that was over
    an hour, and threads do not share it. The sort is 4x faster and
    releases the interpreter. ``tests/test_outlier_median.py`` holds the
    equality."""
    ordered = np.sort(np.moveaxis(stack, 0, -1), axis=-1)
    n = stack.shape[0] - np.isnan(stack).sum(axis=0)
    last = stack.shape[0] - 1
    low = np.take_along_axis(
        ordered, np.clip((n - 1) // 2, 0, last)[..., None], axis=-1)[..., 0]
    high = np.take_along_axis(
        ordered, np.clip(n // 2, 0, last)[..., None], axis=-1)[..., 0]
    del ordered
    with np.errstate(invalid='ignore', over='ignore'):
        med = np.mean(np.stack([low, high]), axis=0, dtype=stack.dtype)
    med[n == 0] = np.nan
    return med


def _median_block(singles, out, y0, y1, x0, x1):
    """Median, minimum, the minimum's variance and the contributor count of
    one block of the grid, written into the arrays of ``out``."""
    members = [s for s in singles
               if s[1].start < y1 and s[1].stop > y0
               and s[2].start < x1 and s[2].stop > x0]
    if not members:
        return
    # A thread's stack is its members times the block, and the median takes
    # three times that: 1,000 chips deep, a 1024-pixel block is 12 GB a
    # thread. A deep block is done in quarters (each pixel is its own).
    if (len(members) * (y1 - y0) * (x1 - x0) * 4 > _STACK_BYTES
            and min(y1 - y0, x1 - x0) > 64):
        ym, xm = (y0 + y1) // 2, (x0 + x1) // 2
        for b in ((y0, ym, x0, xm), (y0, ym, xm, x1),
                  (ym, y1, x0, xm), (ym, y1, xm, x1)):
            _median_block(members, out, *b)
        return
    stack = np.full((len(members), y1 - y0, x1 - x0), np.nan, dtype=np.float32)
    for k, (path, sly, slx, _, _) in enumerate(members):
        single = np.load(path, mmap_mode='r')
        ya, yb = max(sly.start, y0), min(sly.stop, y1)
        xa, xb = max(slx.start, x0), min(slx.stop, x1)
        stack[k, ya - y0:yb - y0, xa - x0:xb - x0] = single[
            ya - sly.start:yb - sly.start, xa - slx.start:xb - slx.start]
    n = np.isfinite(stack).sum(axis=0).astype(np.int16)
    # all-NaN columns warn; :func:`_median_stack` silences that around all
    # the blocks (catch_warnings is not thread-safe, so not here)
    med = _nanmedian(stack)
    low = np.nanmin(stack, axis=0)
    which = np.argmin(np.where(np.isfinite(stack), stack, np.inf), axis=0)
    levels = np.array([m[3] for m in members], dtype=np.float32)
    coefs = np.array([m[4] for m in members], dtype=np.float32)
    with np.errstate(invalid='ignore'):
        v = levels[which] + coefs[which] * np.clip(low, 0, None)
    out['median'][y0:y1, x0:x1] = med
    out['minimum'][y0:y1, x0:x1] = low
    out['var_min'][y0:y1, x0:x1] = np.where(n > 0, v, 0.0)
    out['count'][y0:y1, x0:x1] = n


def _median_stack(singles, out, block, threads=1):
    """:func:`_median_block` over the whole grid, block by block (blocks are
    disjoint, so threads write without a lock)."""
    from concurrent.futures import ThreadPoolExecutor

    ny, nx = out['median'].shape
    blocks = [(y0, min(y0 + block, ny), x0, min(x0 + block, nx))
              for y0 in range(0, ny, block) for x0 in range(0, nx, block)]
    with warnings.catch_warnings():
        warnings.simplefilter('ignore', RuntimeWarning)
        if threads <= 1:
            for b in blocks:
                _median_block(singles, out, *b)
            return
        with ThreadPoolExecutor(int(threads)) as ex:
            list(ex.map(lambda b: _median_block(singles, out, *b), blocks))


def _minmed(out, nsigma, max_n, band=2048):
    """Where two to ``max_n`` chips overlap, take the minimum instead of the
    median when the median stands above it by more than the noise allows
    (AstroDrizzle's ``minmed``, with its lower threshold next to the pixels
    where the minimum was taken). In row bands, each with a row of halo for
    the 3x3 neighborhood, so a field-sized grid needs one band in memory.
    Changes ``out['median']`` in place; returns the number of pixels taken."""
    from scipy.ndimage import binary_dilation

    if max_n < 2:
        return 0
    median, minimum = out['median'], out['minimum']
    var_min, count = out['var_min'], out['count']
    ny = median.shape[0]
    n_min = 0
    # A band's halo row is the last row of the band before, which must still
    # hold the unmodified median: each band's choice is applied only after
    # the next band has been decided.
    pending = None
    for y0 in range(0, ny, band):
        y1 = min(y0 + band, ny)
        h0, h1 = max(y0 - 1, 0), min(y1 + 1, ny)
        c = np.asarray(count[h0:h1])
        few = (c >= 2) & (c <= int(max_n))
        with np.errstate(invalid='ignore', divide='ignore'):
            excess = ((np.asarray(median[h0:h1]) - np.asarray(minimum[h0:h1]))
                      / np.sqrt(np.asarray(var_min[h0:h1])))
        take = few & (excess > float(nsigma[0]))
        near = binary_dilation(take, structure=np.ones((3, 3), bool)) & few
        take |= near & (excess > float(nsigma[1]))
        take = take[y0 - h0:y1 - h0]
        n_min += int(take.sum())
        if pending is not None:
            _take_minimum(median, minimum, *pending)
        pending = (y0, y1, take)
    if pending is not None:
        _take_minimum(median, minimum, *pending)
    return n_min


def _take_minimum(median, minimum, y0, y1, take):
    rows = np.asarray(median[y0:y1])
    rows[take] = np.asarray(minimum[y0:y1])[take]
    median[y0:y1] = rows


def _test_chip(chip, grid, out_shape, median, count, *, snr, scale,
               min_contributors, protect=None, margin=8, grow=None):
    """Blot the median onto ``chip`` and run the test (steps 3 and 4 of the
    module docstring). Works on a crop of the grid around the chip's
    footprint, ``margin`` pixels wider: the erosion and the interpolation
    reach three pixels, so the crop gives what the whole grid would.
    ``median`` and ``count`` may be memory-mapped. With ``grow`` (the
    keywords of ``grow_outlier_regions``), large flagged regions are grown
    afterwards. Returns ``(mask, stats)``; ``stats['grown']`` is the mask of
    the pixels the growth added, or None."""
    from scipy.ndimage import binary_erosion
    from stcal.outlier_detection.utils import flag_resampled_crs

    from campfire_pipeline.imaging.drizzle import _prepare_chip_input

    prep = _prepare_chip_input(chip, grid, out_shape, weight_type='ivm')
    good, var_bg, coefficient, factor = _noise_terms(prep)
    in_shape = prep['in_shape']
    ny, nx = out_shape
    y0, y1 = max(prep['sly'].start - margin, 0), min(prep['sly'].stop + margin, ny)
    x0, x1 = max(prep['slx'].start - margin, 0), min(prep['slx'].stop + margin, nx)
    med = np.asarray(median[y0:y1, x0:x1], dtype=np.float32)
    finite = np.isfinite(med)
    filled = np.where(finite, med, 0.0).astype(np.float32)
    solid = binary_erosion(finite, structure=np.ones((3, 3), bool),
                           iterations=3).astype(np.float32)
    enough = (np.asarray(count[y0:y1, x0:x1]) >= int(min_contributors)
              ).astype(np.float32)
    pixmap = prep['pixmap'].copy()
    pixmap[..., 0] -= x0
    pixmap[..., 1] -= y0
    model = _blot(filled, pixmap, in_shape, 'poly5')
    covered = _blot(solid, pixmap, in_shape, 'linear') > 0.999
    shared = _blot(enough, pixmap, in_shape, 'nearest') > 0.5
    testable = good & covered & shared & np.isfinite(model)
    kept_out = 0
    if protect is not None:
        if not isinstance(protect, np.ndarray):      # circles: draw them
            protect = protection_mask(in_shape, protect)
        kept_out = int((testable & protect).sum())
        testable &= ~protect
    sigma = np.sqrt(var_bg + coefficient * np.clip(model, 0, None))
    # The test is the routine the JWST pipeline's outlier step runs (stcal's
    # flag_resampled_crs): |pixel - blot| against scale * gradient(blot) +
    # snr * error, a first pass and a second, lower one on the pixels next to
    # what the first found. A pixel that is not to be tested is handed over
    # equal to the blot, so it neither is flagged nor seeds its neighbors.
    data = np.where(testable, prep['data'], model).astype(np.float32)
    with np.errstate(invalid='ignore'):
        mask = flag_resampled_crs(
            data, sigma.astype(np.float32), model.astype(np.float32),
            snr[0], snr[1], scale[0], scale[1], 0.0).astype(bool)
    mask &= testable
    stats = {
        'n_flagged': int(mask.sum()),
        'n_testable': int(testable.sum()), 'n_good': int(good.sum()),
        'n_protected': kept_out, 'poisson_coefficient': coefficient,
        'noise_scale': factor, 'grown': None,
    }
    if grow is not None:
        stats['n_large'], stats['n_grown'], stats['grown'] = _grow(
            prep['data'], mask, good, grow)
        if stats['grown'] is not None:
            if protect is not None:      # a protected star is not grown over
                stats['grown'] &= ~protect
                stats['n_grown'] = int(stats['grown'].sum())
            mask |= stats['grown']
    return mask, stats


def _grow(data, mask, good, grow):
    """Grow the large regions of a chip's flags (``steps/outlier.py:
    grow_outlier_regions``). Returns ``(regions grown, pixels added, their
    mask or None)``; a pixel that was unusable before the test seeds
    nothing."""
    from jwst.datamodels.dqflags import pixel as pixel_flags

    from campfire_pipeline.imaging.steps.outlier import grow_outlier_regions

    dq = np.where(mask, np.uint32(pixel_flags['OUTLIER']), np.uint32(0))
    return grow_outlier_regions(data, dq, preexisting_dnu=~good, **grow)


def _test_chip_on_disk(chip, grid, out_shape, median_path, count_path,
                       kwargs):
    """:func:`_test_chip` with the median and count read from their files,
    for a worker process."""
    median = np.load(median_path, mmap_mode='r')
    count = np.load(count_path, mmap_mode='r')
    return _test_chip(chip, grid, out_shape, median, count, **kwargs)


def _grid_arrays(out_shape, directory=None):
    """The full-grid arrays of the median stage: in memory, or as
    memory-mapped ``.npy`` files in ``directory``."""
    specs = {'median': (np.float32, np.nan), 'minimum': (np.float32, np.nan),
             'var_min': (np.float32, 0.0), 'count': (np.int16, 0)}
    out = {}
    for name, (dtype, fill) in specs.items():
        if directory is None:
            out[name] = np.full(out_shape, fill, dtype=dtype)
        else:
            a = np.lib.format.open_memmap(os.path.join(directory, f'{name}.npy'),
                                          mode='w+', dtype=dtype,
                                          shape=out_shape)
            if fill != 0:
                # in bands: a field-sized grid need not fit in memory
                for y in range(0, out_shape[0], 1024):
                    a[y:y + 1024] = fill
            out[name] = a
    return out


def detect_outliers(chips, *, snr=(3.5, 3.0), scale=(1.2, 0.7),
                    pixfrac=1.0, kernel='square', pixel_scale=None,
                    minmed_nsigma=(4.0, 3.0), minmed_max_n=3,
                    min_contributors=2, maskpt=_MASKPT, block=1024,
                    workdir=None, protect=None, flag_keys=None):
    """Outlier masks for ``chips`` (one filter, one frame).

    ``maskpt``: a single drizzle's pixel enters the median only if its weight
    is at least this fraction of that chip's median weight (0 lets every
    pixel with any weight in).

    ``protect`` is an optional ``{chip.key: bool array}`` of pixels that are
    never flagged; they still enter the median.

    ``flag_keys`` names the chips to flag (default: all of them). The grid
    then covers those chips only, and the others are comparison material
    where they fall on it: this is the per-visit pass, a visit's chips flagged
    against themselves and whatever overlaps them. A chip that is not to be
    flagged and misses the grid is left out.

    Returns ``{'flags': {chip.key: bool array, True at an outlier},
    'stats': {chip.key: {...}}, 'grid': TileGrid, 'median': float32 array,
    'n_contributors': int16 array}``, with ``flags`` and ``stats`` for the
    flagged chips. The masks cover good pixels only: a pixel the adapter
    already calls bad is never reported.
    """
    chips = list(chips)
    keys = [c.key for c in chips]
    if len(set(keys)) != len(keys):
        raise ValueError('detect_outliers: chip keys must be unique')
    if flag_keys is None:
        targets = chips
    else:
        wanted = set(flag_keys)
        targets = [c for c in chips if c.key in wanted]
        if len(targets) != len(wanted):
            raise ValueError('detect_outliers: flag_keys names chips that '
                             'were not given')
    target_keys = {c.key for c in targets}
    grid = stack_grid(targets, pixel_scale=pixel_scale)
    out_shape = grid.array_shape
    ny, nx = out_shape
    log(f'outlier: {len(targets)} chips to flag, {len(chips) - len(targets)} '
        f'more to compare with, on a {nx}x{ny} grid at '
        f'{grid.pixel_scale:.4f} arcsec')

    tmp = tempfile.mkdtemp(prefix='.outlier_', dir=workdir)
    try:
        singles = _drizzle_singles(chips, grid, out_shape, tmp,
                                   required=target_keys, pixfrac=pixfrac,
                                   kernel=kernel, maskpt=maskpt)
        out = _grid_arrays(out_shape)
        _median_stack(singles, out, block)
        n_min = _minmed(out, minmed_nsigma, minmed_max_n)
        median, count = out['median'], out['count']
        del out
        log(f'outlier: median built; minimum taken at {n_min} grid pixels; '
            f'{int((count >= min_contributors).sum())} of '
            f'{int((count > 0).sum())} covered pixels have at least '
            f'{min_contributors} contributors')
        flags, stats = {}, {}
        for chip in targets:
            flags[chip.key], stats[chip.key] = _test_chip(
                chip, grid, out_shape, median, count, snr=snr, scale=scale,
                min_contributors=min_contributors,
                protect=(protect or {}).get(chip.key))
        return {'flags': flags, 'stats': stats, 'grid': grid, 'median': median,
                'n_contributors': count}
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# --- a visit, written to the combine flag files ------------------------------

def _centers(chips):
    """``(ra, dec)`` in degrees of each chip's central pixel."""
    out = []
    for c in chips:
        ny, nx = c.shape
        ra, dec = c.pixel_to_world(np.array([0.5 * (nx - 1)]),
                                   np.array([0.5 * (ny - 1)]))
        out.append((float(np.asarray(ra)[0]), float(np.asarray(dec)[0])))
    return np.array(out).reshape(-1, 2)


def _separation(a, b):
    """Angular distance in arcsec between ``(ra, dec)`` points (small angles)."""
    dra = (a[..., 0] - b[..., 0] + 180.0) % 360.0 - 180.0
    cosd = np.cos(np.radians(0.5 * (a[..., 1] + b[..., 1])))
    return np.hypot(dra * cosd, a[..., 1] - b[..., 1]) * 3600.0


def _size(chip):
    """Diagonal of a chip in arcsec."""
    return float(np.hypot(*chip.shape) * np.sqrt(chip.pixel_area_arcsec2))


def spatial_groups(chips, centers, fraction=0.35):
    """Indices of ``chips`` grouped so that the members of a group lie within
    ``fraction`` of a chip diagonal of the group's first member: the dithers
    of one detector, when the dither is small against the detector."""
    groups = []
    seeds = []
    for i, chip in enumerate(chips):
        for g, seed in enumerate(seeds):
            if _separation(centers[i], centers[seed]) <= fraction * _size(chip):
                groups[g].append(i)
                break
        else:
            seeds.append(i)
            groups.append([i])
    return groups


def _record(chip, mask, stats, flags_dir, plot=False):
    """Write ``mask`` to ``chip``'s combine flag file (the ``OUT`` plane and
    ``CFP_OUT``), on top of the outlier flags it already carries. Returns the
    number of newly flagged pixels."""
    from campfire_pipeline.common import cfp
    from campfire_pipeline.imaging import flags
    from jwst.datamodels.dqflags import pixel as pixel_flags

    bit = np.uint32(pixel_flags['OUTLIER'] | pixel_flags['DO_NOT_USE'])
    name = os.path.basename(chip.path).removesuffix('.fits')
    warn_if_suspect('outlier', name, stats['n_flagged'] / max(stats['n_good'], 1),
                    log)
    earlier = flags.read_plane(flags_dir, chip.path, 'OUT')
    bits = np.where(mask, bit, np.uint32(0)).astype(np.uint32)
    if earlier is not None:
        bits |= np.asarray(earlier, dtype=np.uint32)
    flags.write_plane(flags_dir, chip.path, 'OUT', bits, cfp.iso_now())
    if plot:
        from campfire_pipeline.imaging.plots import plot_outlier
        plot_outlier(chip.load().sci, mask,
                     save_file=os.path.join(flags_dir, f'{name}_outlier.pdf'),
                     title=f'{name}: outlier')
    return stats['n_flagged']


def flag_visit_chips(chips, visit_files, flags_dir, *, snr, scale, pixfrac=1.0,
                     kernel='square', maskpt=_MASKPT, plot=False, **detect):
    """Flag the chips of ``visit_files`` against all of ``chips`` and write
    the result to their combine flag files (the ``OUT`` plane and ``CFP_OUT``;
    ``imaging/flags.py``).

    ``chips`` were opened with ``flags_dir``, so they are read as the combine
    sees them: masks, bad pixels and earlier outlier flags already out. What
    is written is those earlier flags plus the new ones, as NIRCam's pass
    does. Returns ``{path: number of newly flagged pixels}``.
    """
    chips = list(chips)
    wanted = set(visit_files)
    targets = [c for c in chips if c.path in wanted]
    if not targets:
        return {}
    all_centers = _centers(chips)
    target_centers = _centers(targets)
    counts = {}
    for members in spatial_groups(targets, target_centers):
        group = [targets[i] for i in members]
        # comparison material: whatever can reach the group's grid
        reach = max(_separation(target_centers[members[0]],
                                target_centers[i]) for i in members)
        near = [c for c, ctr in zip(chips, all_centers)
                if _separation(ctr, target_centers[members[0]])
                <= reach + 0.5 * (_size(c) + _size(group[0]))]
        result = detect_outliers(
            near, flag_keys=[c.key for c in group], snr=snr, scale=scale,
            pixfrac=pixfrac, kernel=kernel, maskpt=maskpt,
            workdir=_work_root(flags_dir),
            **detect)
        for chip in group:
            counts[chip.path] = _record(
                chip, result['flags'][chip.key], result['stats'][chip.key],
                flags_dir, plot)
    log(f'  outlier: flagged {sum(counts.values())} new pixels across '
        f'{len(counts)} visit exposures')
    return counts


def flag_chips_once(chips, target_files, flags_dir, *, snr, scale,
                    pixfrac=1.0, kernel='square', maskpt=_MASKPT,
                    minmed_nsigma=(4.0, 3.0), minmed_max_n=3,
                    min_contributors=2, block=1024, processes=1,
                    workdir=None, plot=False):
    """Flag the chips of ``target_files`` against all of ``chips`` in one
    pass, and write the result to their combine flag files as
    :func:`flag_visit_chips` does. Returns ``{path: newly flagged pixels}``.

    :func:`flag_visit_chips` builds a grid per group of a visit (one
    detector's dithers) and drizzles onto it every chip that can reach it.
    That suits NIRCam, whose detectors are small against the area a visit
    covers. A Roman detector is larger than a sky cell, so every chip near a
    cell reaches every group, and each chip is drizzled once per group: tens
    of times over. Here each chip is drizzled once, onto one grid covering
    all of ``chips``; one median is built; every target chip is blotted from
    it and tested. A grid pixel's median comes from the chips that cover it
    either way, so the flags are those of the per-visit pass, up to the
    resampling onto a different grid.

    The flags are whole-chip: the grid covers every chip, so a chip is tested
    everywhere, whatever tile the combine was asked for, and the flag files
    stay shared by the tiles of the filter. The grid can be the size of the
    field: its arrays are memory-mapped files and the median is built block
    by block, so memory holds one block's stack and one chip. The single
    drizzles (each chip's footprint) and those arrays go to a private
    directory under ``workdir`` (default: ``flags_dir``), removed at the end:
    about 70 MB per 4k x 4k exposure at the native scale, plus 14 bytes per
    grid pixel for the arrays. ``processes`` drizzles and tests chips in that
    many worker processes, and builds the median on that many threads. Each
    chip's flags are written as soon as its test is done, with at most
    ``2 * processes`` results waiting, so memory does not grow with the
    number of chips.
    """
    chips = list(chips)
    keys = [c.key for c in chips]
    if len(set(keys)) != len(keys):
        raise ValueError('flag_chips_once: chip keys must be unique')
    wanted = set(target_files)
    targets = [c for c in chips if c.path in wanted]
    if not targets:
        return {}
    grid = stack_grid(chips)
    out_shape = grid.array_shape
    ny, nx = out_shape
    log(f'outlier: one pass, {len(targets)} chips to flag of {len(chips)}, on '
        f'a {nx}x{ny} grid at {grid.pixel_scale:.4f} arcsec')
    tmp = tempfile.mkdtemp(prefix='.outlier_', dir=workdir or flags_dir)
    try:
        singles = _drizzle_singles(
            chips, grid, out_shape, tmp, required={c.key for c in targets},
            pixfrac=pixfrac, kernel=kernel, maskpt=maskpt,
            processes=processes)
        log(f'outlier: {len(singles)} single drizzles done')
        out = _grid_arrays(out_shape, directory=tmp)
        _median_stack(singles, out, block, threads=processes)
        n_min = _minmed(out, minmed_nsigma, minmed_max_n)
        for a in out.values():
            a.flush()
        log(f'outlier: median built; minimum taken at {n_min} grid pixels')
        kwargs = dict(snr=snr, scale=scale, min_contributors=min_contributors)
        median_path = os.path.join(tmp, 'median.npy')
        count_path = os.path.join(tmp, 'count.npy')
        counts = {}
        pool = _pool(processes, len(targets))
        if pool is None:
            for c in targets:
                mask, stats = _test_chip(c, grid, out_shape, out['median'],
                                         out['count'], **kwargs)
                counts[c.path] = _record(c, mask, stats, flags_dir, plot)
        else:
            from concurrent.futures import FIRST_COMPLETED, wait

            # a bounded window of tests in flight: each chip's mask is
            # written and dropped as it arrives, not held to the end
            todo = iter(targets)
            running = {}
            with pool:
                while True:
                    while len(running) < 2 * int(processes):
                        c = next(todo, None)
                        if c is None:
                            break
                        running[pool.submit(_test_chip_on_disk, c, grid,
                                            out_shape, median_path,
                                            count_path, kwargs)] = c
                    if not running:
                        break
                    done, _ = wait(running, return_when=FIRST_COMPLETED)
                    for f in done:
                        c = running.pop(f)
                        mask, stats = f.result()
                        counts[c.path] = _record(c, mask, stats, flags_dir,
                                                 plot)
        del out
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    log(f'  outlier: flagged {sum(counts.values())} new pixels across '
        f'{len(counts)} exposures')
    return counts


# --- blocks of a region's grid ---------------------------------------------------

#: Grid pixels a chip's window reaches beyond its outline, and the grid of a
#: pass beyond the windows of the chips it flags: more than the test's own
#: reach (:func:`_test_chip`: its crop's margin and a chip window's).
WINDOW_PAD = 8
GRID_MARGIN = 24


def chip_window(chip, grid, pad=WINDOW_PAD):
    """``(x0, y0, nx, ny)``: the window of *grid* that holds *chip* whole,
    *pad* pixels to spare. It depends on the chip and the grid's parent
    only, never on which pass asks."""
    ny, nx = chip.shape
    t = np.linspace(0.0, 1.0, 33)
    xs = np.concatenate([t * (nx - 1), np.full(33, nx - 1.0),
                         t * (nx - 1), np.zeros(33)])
    ys = np.concatenate([np.zeros(33), t * (ny - 1),
                         np.full(33, ny - 1.0), t * (ny - 1)])
    x, y = grid.world_to_pixel(*chip.pixel_to_world(xs, ys))
    x0, y0 = int(np.floor(x.min())) - pad, int(np.floor(y.min())) - pad
    x1, y1 = int(np.ceil(x.max())) + pad + 1, int(np.ceil(y.max())) + pad + 1
    return x0, y0, x1 - x0, y1 - y0


def _drizzle_single_window(chip, grid, path, pixfrac, kernel, maskpt):
    """Drizzle *chip* by itself onto its own window of *grid*
    (:func:`chip_window`) and save it at *path*. Returns ``(path, window,
    background variance, source coefficient)``. The chip lies wholly on the
    window, so the single drizzle is the same in every pass."""
    from drizzle.resample import Drizzle

    from campfire_pipeline.imaging.drizzle import (
        _add_image_kwargs, _prepare_chip_input,
    )

    window = chip_window(chip, grid)
    x0, y0, nx, ny = window
    prep = _prepare_chip_input(chip, grid.window(x0, y0, nx, ny), (ny, nx),
                               weight_type='ivm')
    if prep is None:
        raise RuntimeError(f'outlier: {chip.key} missed its own window')
    driz = Drizzle(out_shape=(ny, nx), kernel=kernel, fillval='NaN',
                   disable_ctx=True)
    driz.add_image(data=prep['data'], **_add_image_kwargs(prep, pixfrac))
    sci, wht = driz.out_img, driz.out_wht
    good, var_bg, coefficient, _ = _noise_terms(prep)
    positive = wht[wht > 0]
    if positive.size:
        sci = np.where(
            (wht > 0) & (wht >= float(maskpt) * np.median(positive)),
            sci, np.nan)
    np.save(path, sci.astype(np.float32))
    level = float(np.median(var_bg[good])) if good.any() else np.inf
    return (path, window, level, coefficient)


class SingleStore:
    """The single drizzles of one job, kept between its passes.

    A pass of :func:`flag_chips_block` drizzles every chip of its stack, and
    a chip near the edge of a pass is in the stacks of its neighbours too.
    Its single drizzle depends on the chip and the region's grid only
    (:func:`_drizzle_single_window`), so the passes of a job can share it:
    a pass makes the ones the store lacks and names those a later pass
    needs, and the rest are deleted as it ends. ``scope`` tells apart what
    must not be shared: the grids of two regions.
    """

    def __init__(self, directory):
        self.directory = tempfile.mkdtemp(prefix='.outlier_singles_',
                                          dir=directory)
        self._made = {}
        self._n = 0
        self.reused = 0

    def get(self, scope, chip):
        return self._made.get((scope, chip.key))

    def new_path(self):
        self._n += 1
        return os.path.join(self.directory, f'{self._n:07d}.npy')

    def put(self, scope, chip, single):
        self._made[(scope, chip.key)] = single

    def drop(self, scope, chips):
        """Forget, and delete, the singles of *chips*."""
        for chip in chips:
            single = self._made.pop((scope, chip.key), None)
            if single is not None:
                try:
                    os.remove(single[0])
                except OSError:
                    pass

    def close(self):
        self._made.clear()
        shutil.rmtree(self.directory, ignore_errors=True)


def _record_block(chip, mask, stats, flags_dir, cards, plot=False):
    """Make *mask* the ``OUT`` plane of *chip*'s flag file
    (``flags.set_plane``: it replaces the plane, and a file whose flags did
    not change keeps its token). ``CFP_OUT`` is the time, or what the growth
    of large regions did when it ran. With ``plot``, the chip and its flags
    are drawn next to the flag file. Returns whether the flags changed."""
    from campfire_pipeline.common import cfp
    from campfire_pipeline.imaging import flags
    from jwst.datamodels.dqflags import pixel as pixel_flags

    bit = np.uint32(pixel_flags['OUTLIER'] | pixel_flags['DO_NOT_USE'])
    name = os.path.basename(chip.path).removesuffix('.fits')
    warn_if_suspect('outlier', name,
                    stats['n_flagged'] / max(stats['n_good'], 1), log)
    bits = np.where(mask, bit, np.uint32(0)).astype(np.uint32)
    stamp = cfp.iso_now()
    if 'n_large' in stats:
        stamp = (f"grow_large_regions: {stats['n_large']} regions, "
                 f"+{stats['n_grown']} px")
        if stats['n_large']:
            log(f"  outlier grow: {name}: {stats['n_large']} large regions, "
                f"+{stats['n_grown']} px flagged")
    changed = flags.set_plane(flags_dir, chip.path, 'OUT', bits, stamp,
                              cards=cards)
    if plot:
        from campfire_pipeline.imaging.plots import plot_outlier
        grown = stats.get('grown')
        plot_outlier(chip.load().sci,
                     mask if grown is None else mask & ~grown, grown=grown,
                     save_file=os.path.join(flags_dir, f'{name}_outlier.pdf'),
                     title=f'{name}: outlier')
    return changed


def flag_chips_block(chips, target_files, flags_dir, grid, *, snr, scale,
                     cards=None, pixfrac=1.0, kernel='square', maskpt=_MASKPT,
                     minmed_nsigma=(4.0, 3.0), minmed_max_n=3,
                     min_contributors=2, block=1024, processes=1,
                     workdir=None, store=None, scope=None, keep=(),
                     grow=None, plot=False, protect=None):
    """Flag the chips of ``target_files`` against all of ``chips`` on a
    window of ``grid`` (a region's grid at the detector's scale), and make
    the result the ``OUT`` plane of their flag files. Returns ``{path:
    (flagged pixels, whether the flags changed)}``.

    ``chips`` must hold every chip that overlaps a chip to flag, read
    without their outlier flags, in a fixed order. ``cards`` (``{path:
    {card: value}}``) are written to each flag file with its plane. The
    module docstring says why a chip's flags do not depend on the pass.

    With a ``store`` (:class:`SingleStore`), single drizzles already in it
    under ``scope`` are used as they are, and those of the paths in ``keep``
    stay in it for a later pass; the flags are the same either way.

    ``grow`` is handed to the test (:func:`_test_chip`); ``plot`` draws each
    flagged chip (:func:`_record_block`). ``protect`` is ``{chip.key:
    circles}`` of pixels that are never flagged (:func:`star_protection`);
    they still enter the median.
    """
    chips = list(chips)
    keys = [c.key for c in chips]
    if len(set(keys)) != len(keys):
        raise ValueError('flag_chips_block: chip keys must be unique')
    wanted = set(target_files)
    targets = [c for c in chips if c.path in wanted]
    if not targets:
        return {}
    windows = [chip_window(c, grid) for c in targets]
    gx0 = min(w[0] for w in windows) - GRID_MARGIN
    gy0 = min(w[1] for w in windows) - GRID_MARGIN
    nx = max(w[0] + w[2] for w in windows) + GRID_MARGIN - gx0
    ny = max(w[1] + w[3] for w in windows) + GRID_MARGIN - gy0
    pass_grid = grid.window(gx0, gy0, nx, ny)
    out_shape = (ny, nx)
    log(f'outlier: block pass, {len(targets)} chips to flag of {len(chips)}, '
        f'on a {nx}x{ny} window at {grid.pixel_scale:.3f} arcsec')
    tmp = tempfile.mkdtemp(prefix='.outlier_', dir=workdir or flags_dir)
    try:
        made = [None if store is None else store.get(scope, c) for c in chips]
        n_reused = sum(m is not None for m in made)
        jobs = [(i, chip, store.new_path() if store is not None
                 else os.path.join(tmp, f'{i:05d}.npy'))
                for i, chip in enumerate(chips) if made[i] is None]
        pool = _pool(processes, len(jobs))
        if pool is None:
            for i, c, path in jobs:
                made[i] = _drizzle_single_window(c, grid, path, pixfrac,
                                                 kernel, maskpt)
        else:
            with pool:
                futures = [(i, pool.submit(_drizzle_single_window, c, grid,
                                           path, pixfrac, kernel, maskpt))
                           for i, c, path in jobs]
                for i, f in futures:
                    made[i] = f.result()
        if store is not None:
            for c, single in zip(chips, made):
                store.put(scope, c, single)
            store.reused += n_reused
        # each single as slices of the pass's grid (it may reach beyond it)
        singles = [(path, slice(y0 - gy0, y0 - gy0 + h),
                    slice(x0 - gx0, x0 - gx0 + w), level, coefficient)
                   for path, (x0, y0, w, h), level, coefficient in made]
        log(f'outlier: {len(singles)} single drizzles done'
            + (f' ({n_reused} from an earlier pass)' if n_reused else ''))
        out = _grid_arrays(out_shape, directory=tmp)
        _median_stack(singles, out, block, threads=processes)
        if store is not None:
            wanted_later = set(keep)
            store.drop(scope, [c for c in chips if c.path not in wanted_later])
        n_min = _minmed(out, minmed_nsigma, minmed_max_n)
        for a in out.values():
            a.flush()
        log(f'outlier: median built; minimum taken at {n_min} grid pixels')
        kwargs = dict(snr=snr, scale=scale, min_contributors=min_contributors,
                      grow=grow)
        median_path = os.path.join(tmp, 'median.npy')
        count_path = os.path.join(tmp, 'count.npy')
        results = {}
        factors = []

        def record(c, mask, stats):
            factors.append(stats['noise_scale'])
            results[c.path] = (stats['n_flagged'], _record_block(
                c, mask, stats, flags_dir, (cards or {}).get(c.path),
                plot=plot))

        pool = _pool(processes, len(targets))
        if pool is None:
            for c in targets:
                record(c, *_test_chip(c, pass_grid, out_shape, out['median'],
                                      out['count'], **kwargs,
                                      protect=(protect or {}).get(c.key)))
        else:
            from concurrent.futures import FIRST_COMPLETED, wait
            todo = iter(targets)
            running = {}
            with pool:
                while True:
                    while len(running) < 2 * int(processes):
                        c = next(todo, None)
                        if c is None:
                            break
                        running[pool.submit(
                            _test_chip_on_disk, c, pass_grid, out_shape,
                            median_path, count_path,
                            dict(kwargs, protect=(protect or {}).get(c.key))
                        )] = c
                    if not running:
                        break
                    done, _ = wait(running, return_when=FIRST_COMPLETED)
                    for f in done:
                        record(running.pop(f), *f.result())
        del out
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    log(f"  outlier: {sum(n for n, _ in results.values())} pixels flagged "
        f"across {len(results)} exposures; the flags of "
        f"{sum(changed for _, changed in results.values())} changed; "
        f"measured over stated noise {min(factors):.2f} to {max(factors):.2f}")
    return results
