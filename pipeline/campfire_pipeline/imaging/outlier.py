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

The grid covers the chips to be flagged (``flag_keys``).
:func:`flag_visit_chips` flags a visit in groups of chips that lie on top of
each other (one detector's dithers), so the memory needed grows neither with
the field nor with the number of detectors in the focal plane.

Memory: the single drizzles are kept on disk in a private directory (one array
per chip, its footprint only) and read back block by block for the median; the
full-grid arrays held in memory are the median, the minimum, its variance and
the contributor count.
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


def _noise_terms(prep):
    """Background variance per pixel, and the source term's coefficient.

    From what the drizzle preparation returns for a chip: ``weight`` is the
    inverse background variance (zero where the pixel is unusable) and
    ``var_total`` the full variance. The source term is modelled as
    ``coefficient * flux``; the coefficient is the median of (variance above
    background) / flux over the chip's bright pixels, and 0 when the chip has
    too few of them to say.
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
    return good, var_bg, coefficient


def _blot(image, pixmap, in_shape, interp):
    from drizzle.resample import blot_image

    # surface brightness in, surface brightness out: no intensity scaling
    return blot_image(
        np.ascontiguousarray(image, dtype=np.float32), pixmap=pixmap,
        output_pixel_shape=(int(in_shape[1]), int(in_shape[0])),
        iscale=1.0, interp=interp)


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
    from scipy.ndimage import binary_dilation, binary_erosion
    from stcal.outlier_detection.utils import flag_resampled_crs

    from campfire_pipeline.imaging.drizzle import (_prepare_chip_input,
                                                   drizzle_tile_singles)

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
        # -- 1. single drizzles, kept on disk ------------------------------
        singles = []          # (path, sly, slx, var_bg scalar, coefficient)
        for chip in chips:
            # one chip at a time: the generator skips a chip that misses the
            # grid, which only a comparison chip can
            drizzled = list(drizzle_tile_singles(
                [chip], grid, out_shape, pixfrac=pixfrac, kernel=kernel,
                weight_type='ivm'))
            if not drizzled:
                if chip.key in target_keys:
                    raise RuntimeError(
                        f'outlier: {chip.key} did not land on the stack grid')
                continue
            sci, wht, prep = drizzled[0]
            good, var_bg, coefficient = _noise_terms(prep)
            positive = wht[wht > 0]
            if positive.size:
                sci = np.where(
                    (wht > 0) & (wht >= float(maskpt) * np.median(positive)),
                    sci, np.nan)
            path = os.path.join(tmp, f'{len(singles):05d}.npy')
            np.save(path, sci.astype(np.float32))
            level = float(np.median(var_bg[good])) if good.any() else np.inf
            singles.append((path, prep['sly'], prep['slx'], level, coefficient))
            del sci, wht, prep, drizzled

        # -- 2. median, minimum and contributor count, block by block -------
        median = np.full(out_shape, np.nan, dtype=np.float32)
        minimum = np.full(out_shape, np.nan, dtype=np.float32)
        var_min = np.zeros(out_shape, dtype=np.float32)
        count = np.zeros(out_shape, dtype=np.int16)
        for y0 in range(0, ny, block):
            for x0 in range(0, nx, block):
                y1, x1 = min(y0 + block, ny), min(x0 + block, nx)
                members = [s for s in singles
                           if s[1].start < y1 and s[1].stop > y0
                           and s[2].start < x1 and s[2].stop > x0]
                if not members:
                    continue
                stack = np.full((len(members), y1 - y0, x1 - x0), np.nan,
                                dtype=np.float32)
                for k, (path, sly, slx, _, _) in enumerate(members):
                    single = np.load(path, mmap_mode='r')
                    ya, yb = max(sly.start, y0), min(sly.stop, y1)
                    xa, xb = max(slx.start, x0), min(slx.stop, x1)
                    stack[k, ya - y0:yb - y0, xa - x0:xb - x0] = single[
                        ya - sly.start:yb - sly.start,
                        xa - slx.start:xb - slx.start]
                n = np.isfinite(stack).sum(axis=0).astype(np.int16)
                with warnings.catch_warnings():
                    warnings.simplefilter('ignore', RuntimeWarning)
                    med = np.nanmedian(stack, axis=0)
                    low = np.nanmin(stack, axis=0)
                which = np.argmin(np.where(np.isfinite(stack), stack, np.inf),
                                  axis=0)
                levels = np.array([m[3] for m in members], dtype=np.float32)
                coefs = np.array([m[4] for m in members], dtype=np.float32)
                with np.errstate(invalid='ignore'):
                    v = levels[which] + coefs[which] * np.clip(low, 0, None)
                median[y0:y1, x0:x1] = med
                minimum[y0:y1, x0:x1] = low
                var_min[y0:y1, x0:x1] = np.where(n > 0, v, 0.0)
                count[y0:y1, x0:x1] = n
                del stack

        # minmed: where few chips overlap, take the minimum if the median
        # stands above it by more than the noise allows.
        n_min = 0
        if minmed_max_n >= 2:
            few = (count >= 2) & (count <= int(minmed_max_n))
            with np.errstate(invalid='ignore'):
                excess = (median - minimum) / np.sqrt(var_min)
            take = few & (excess > float(minmed_nsigma[0]))
            near = binary_dilation(take, structure=np.ones((3, 3), bool)) & few
            take |= near & (excess > float(minmed_nsigma[1]))
            median[take] = minimum[take]
            n_min = int(take.sum())
        del minimum, var_min
        log(f'outlier: median built; minimum taken at {n_min} grid pixels; '
            f'{int((count >= min_contributors).sum())} of '
            f'{int((count > 0).sum())} covered pixels have at least '
            f'{min_contributors} contributors')

        # -- 3 and 4. blot back and test, chip by chip ----------------------
        finite = np.isfinite(median)
        filled = np.where(finite, median, 0.0).astype(np.float32)
        # the interpolation reaches three pixels: keep that far from any hole
        solid = binary_erosion(finite, structure=np.ones((3, 3), bool),
                               iterations=3).astype(np.float32)
        enough = (count >= int(min_contributors)).astype(np.float32)
        flags, stats = {}, {}
        for chip in targets:
            prep = _prepare_chip_input(chip, grid, out_shape, weight_type='ivm')
            good, var_bg, coefficient = _noise_terms(prep)
            in_shape = prep['in_shape']
            pixmap = prep['pixmap']
            model = _blot(filled, pixmap, in_shape, 'poly5')
            covered = _blot(solid, pixmap, in_shape, 'linear') > 0.999
            shared = _blot(enough, pixmap, in_shape, 'nearest') > 0.5
            testable = good & covered & shared & np.isfinite(model)
            kept_out = 0
            if protect is not None and protect.get(chip.key) is not None:
                kept_out = int((testable & protect[chip.key]).sum())
                testable &= ~protect[chip.key]
            sigma = np.sqrt(var_bg + coefficient * np.clip(model, 0, None))
            # The test is the routine the JWST pipeline's outlier step runs
            # (stcal's flag_resampled_crs): |pixel - blot| against
            # scale * gradient(blot) + snr * error, a first pass and a second,
            # lower one on the pixels next to what the first found. A pixel
            # that is not to be tested is handed over equal to the blot, so
            # it neither is flagged nor seeds its neighbors.
            data = np.where(testable, prep['data'], model).astype(np.float32)
            with np.errstate(invalid='ignore'):
                mask = flag_resampled_crs(
                    data, sigma.astype(np.float32), model.astype(np.float32),
                    snr[0], snr[1], scale[0], scale[1], 0.0).astype(bool)
            mask &= testable
            flags[chip.key] = mask
            stats[chip.key] = {
                'n_flagged': int(mask.sum()),
                'n_testable': int(testable.sum()), 'n_good': int(good.sum()),
                'n_protected': kept_out,
                'poisson_coefficient': coefficient,
            }
            del prep, model, pixmap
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
    from campfire_pipeline.common import cfp
    from campfire_pipeline.imaging import flags
    from jwst.datamodels.dqflags import pixel as pixel_flags

    bit = np.uint32(pixel_flags['OUTLIER'] | pixel_flags['DO_NOT_USE'])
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
            pixfrac=pixfrac, kernel=kernel, maskpt=maskpt, workdir=flags_dir,
            **detect)
        for chip in group:
            mask = result['flags'][chip.key]
            stats = result['stats'][chip.key]
            name = os.path.basename(chip.path).removesuffix('.fits')
            fraction = stats['n_flagged'] / max(stats['n_good'], 1)
            warn_if_suspect('outlier', name, fraction, log)
            earlier = flags.read_plane(flags_dir, chip.path, 'OUT')
            bits = np.where(mask, bit, np.uint32(0)).astype(np.uint32)
            if earlier is not None:
                bits |= np.asarray(earlier, dtype=np.uint32)
            flags.write_plane(flags_dir, chip.path, 'OUT', bits, cfp.iso_now())
            counts[chip.path] = stats['n_flagged']
            if plot:
                from campfire_pipeline.nircam.steps._plots import plot_outlier
                plot_outlier(chip.load().sci, mask,
                             save_file=os.path.join(flags_dir,
                                                    f'{name}_outlier.pdf'),
                             title=f'{name}: outlier')
    log(f'  outlier: flagged {sum(counts.values())} new pixels across '
        f'{len(counts)} visit exposures')
    return counts
