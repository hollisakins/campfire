"""Row offsets of an IFU exposure: electronic noise constant along detector rows.

Why it exists. The slices lie along the detector rows, so an offset of a few
rows is a stripe along part of a slice in the cube. Stage 1 cleans the noise
along the columns, and that along the rows for the prism only. Two row-wise
terms are left in the gratings, different in every exposure and the same at
all columns, in pixels that get light and in those that do not (measured on
the Cliff, DD 9433, G235H, 10 dithers; GS-3073, PID 1216, G395H has them too):

- **Odd-even**: odd and even rows sit at two levels, by an amount constant
  within each of the four 512-row amplifiers: up to 1.4e-3 DN/s either way
  on NRS2, 9 times the error of a row's mean in the worst exposure. The
  per-slice background is a median, and the median of a two-level
  distribution lands near either level depending on which rows are masked.
- **Drift**: a smooth variation over a few rows to a whole slice, 2.7e-4
  DN/s rms on NRS2, 1.6e-4 on NRS1. One offset per slice (``slicebg.py``)
  cannot follow it: a slice was 0.09 low on one side of the target and 0.04
  high on the other, zero on average, and the cube had dark stripes beside
  the target, 5% of its flux deep.

How the odd-even term is measured (``odd_even``): the clipped median, per
amplifier, of each pixel's difference from the mean of the rows above and
below, over the sky pixels and those between the slices.

How the drift is measured (``solve``). The rows that matter most are under
the target, where there is no sky. The pixels between the slices are not
enough there: in the rows a slice fills they are only the strip redward of
the spectra, whose level differs from the rest of the detector by as much as
the drift, and a drift taken from them made the stripes beside the Cliff
deeper. The dithers are used instead: they put one position of the sky on
different rows, so what stays with the sky is light and what stays with the
row of an exposure is the offset. Both are unknowns of one least-squares fit:
an image of the sky on the source mask in ``SCENE_BINS`` wavelength bins
(zero off the mask), and one offset per row and exposure, smooth along the
column and drawn to zero as far as the data do not constrain it (``PRIOR``).
The mask is generous, and where every dither of a position is inside it a
level can go to the sky or to the rows: the blank part of the Cliff's mask
came out 3% of the target's flux too low. After a first fit the image is
therefore kept only around positions with light (``DETECT``). Light outside
that area, or outside the mask, is taken for sky here as everywhere in this
stage: a source the imaging does not show belongs in the targets.

Two things keep source light out of the offsets, both found with point
sources injected into real frames:

- The fit is solved to convergence. An image made by averaging the samples
  blurs the core of a source, and the light it misses went to the rows: 3 to
  6% of the flux of a faint source. With the fit it is at most about 0.5%, at any
  brightness: under 0.1% on the Cliff with 3, 4 or 10 exposures, and the
  same test on GS-3073 and QSO1a (PID 5015), prism and G395H.
- Samples the fit cannot describe (``CLIP``) are left out: an emission line
  narrower than a bin otherwise makes a false continuum. A line of S/N 100
  per sample changes a continuum of S/N 8 by 0.3%.

On the Cliff's rows under sources the offsets from two halves of the spectrum
correlate at 0.72 (NRS2), and the frames' scatter around each other in the
slices beside the target falls to half.

The correction is applied to the calibrated frame through each pixel's own
calibration factor (``calibration_factor``: Spec2 only multiplies).
"""

import numpy as np
from scipy.ndimage import (binary_dilation, distance_transform_edt, gaussian_filter,
                           gaussian_filter1d)

AMPLIFIER = 512       # rows read by one amplifier
MIN_EXPOSURES = 3     # below this the sky and the rows cannot be told apart
SLICE_PAD = 2         # pixels from a slice within which an unlit pixel is not used
SOURCE_PAD = 4        # pixels around masked sources left out of the odd-even term
BLOCK = 64            # columns averaged into one sample
SCENE_BINS = 8        # wavelength bins of the image of the sources
SCENE_STEP = 0.06     # arcsec per pixel of that image
DETECT = 3.0          # sigma, in a wavelength bin or in all, for a position to have light
DETECT_SMOOTH = 0.1   # arcsec (sigma) the image is smoothed over to decide it
DETECT_GROW = 0.2     # arcsec kept around such a position
PRIOR = 3e-4          # DN/s, expected rms of the drift
CLIP = 5.0            # sigma; samples further from the fit are left out


def _amplifiers(ny):
    step = AMPLIFIER if ny % AMPLIFIER == 0 else ny
    return [slice(i, i + step) for i in range(0, ny, step)]


def usable_pixels(rate, lit, good, on_source):
    """Pixels free of source light: sky pixels of the slices (*good*) and
    pixels between the slices."""
    near = binary_dilation(on_source, iterations=SOURCE_PAD) if on_source.any() else on_source
    unlit = ~binary_dilation(lit, iterations=SLICE_PAD)
    return np.isfinite(rate) & ~near & (unlit | (lit & good))


def odd_even(image, use, clip=4.0, n_iter=3, min_pixels=1000):
    """Half the odd-minus-even level of each amplifier, as a value per row."""
    a = np.where(use, image, np.nan)
    diff = np.full(a.shape, np.nan)
    diff[1:-1] = 0.5 * (a[1:-1] - 0.5 * (a[:-2] + a[2:]))
    parity = np.where(np.arange(len(a)) % 2, 1.0, -1.0)
    diff *= parity[:, None]
    out = np.zeros(len(a))
    for amp in _amplifiers(len(a)):
        q = diff[amp][1:-1]                 # no difference across two amplifiers
        q = q[np.isfinite(q)]
        if q.size < min_pixels:
            continue
        for _ in range(n_iter):
            m = np.median(q)
            q = q[np.abs(q - m) <= clip * 1.4826 * np.median(np.abs(q - m))]
        out[amp] = np.median(q) * parity[amp]
    return out


def calibration_factor(cal, rate, cal_err, rate_err):
    """Calibrated units per DN/s of every pixel, from a frame and its rate
    image. The errors give it where the rate is too close to zero."""
    with np.errstate(all='ignore'):
        factor = np.where(np.abs(rate) > 1e-6, cal / rate, np.nan)
        spare = cal_err / rate_err
    factor = np.where(np.isfinite(factor) & (factor > 0), factor, spare)
    return np.where(np.isfinite(factor), factor, 0).astype(np.float32)


def samples(residual, err, factor, lam, ra, dec, slicemap, on_source, block=BLOCK,
            min_pixels=16, clip=4.0):
    """Clipped means of a sky-subtracted frame over *block* columns of a row.

    Returns a dict of arrays, one value per sample: ``row``, ``value``,
    ``err``, ``factor``, ``lam``, ``ra``, ``dec`` and ``source`` (the
    fraction of its pixels on the source mask).
    """
    import warnings
    ny, nx = residual.shape
    nb = nx // block
    cut = lambda a: a[:, :nb * block].reshape(ny, nb, block)
    k = cut(slicemap)
    # Where a block holds the ends of two slices, the higher-numbered is used.
    use = (k >= 0) & (k == k.max(axis=2, keepdims=True)) & np.isfinite(cut(residual))
    use &= np.isfinite(cut(err)) & (cut(err) > 0) & (cut(factor) > 0) & np.isfinite(cut(lam))
    keep = use.sum(axis=2) >= min_pixels
    row = np.nonzero(keep)[0]
    use = use[keep]
    v, e = (np.where(use, cut(a)[keep], np.nan) for a in (residual, err))
    with warnings.catch_warnings():
        warnings.simplefilter('ignore', RuntimeWarning)
        use &= np.abs(v - np.nanmedian(v, axis=1, keepdims=True)) < clip * np.nanmedian(
            e, axis=1, keepdims=True)
    n = np.maximum(use.sum(axis=1), 1)
    mean = lambda a: np.where(use, cut(a)[keep], 0).sum(axis=1) / n
    out = dict(row=row, value=mean(residual), factor=mean(factor), lam=mean(lam), ra=mean(ra),
               dec=mean(dec), source=mean(on_source.astype(float)),
               err=np.sqrt(np.where(use, np.nan_to_num(e) ** 2, 0).sum(axis=1)) / n)
    good = use.sum(axis=1) >= min_pixels
    return {key: a[good] for key, a in out.items()}


class _Scene:
    """Bilinear image of the sources in wavelength bins, zero off the mask."""

    def __init__(self, s):
        dec0 = np.median(s['dec'])
        x = (s['ra'] - np.median(s['ra'])) * np.cos(np.radians(dec0)) * 3600 / SCENE_STEP
        y = (s['dec'] - dec0) * 3600 / SCENE_STEP
        x, y = x - x.min(), y - y.min()
        nx, ny = int(x.max()) + 2, int(y.max()) + 2
        edges = np.quantile(s['lam'], np.linspace(0, 1, SCENE_BINS + 1))[1:-1]
        i, j = x.astype(int), y.astype(int)
        base = np.digitize(s['lam'], edges) * nx * ny + j * nx + i
        fx, fy = x - i, y - j
        self.shape = (SCENE_BINS, ny, nx)
        self.size = SCENE_BINS * nx * ny
        self.on = s['source'] > 0
        self.corners = [(base + b * nx + a, np.abs(1 - a - fx) * np.abs(1 - b - fy))
                        for a in (0, 1) for b in (0, 1)]

    def at_samples(self, image):
        return np.where(self.on, sum(f * image[k] for k, f in self.corners), 0)

    def transpose(self, value):
        value = np.where(self.on, value, 0)
        return sum(np.bincount(k, f * value, self.size) for k, f in self.corners)


    def keep_light(self, value, weight):
        """Drop from the image the positions where *value* shows no light."""
        value = np.where(self.on, value, 0)
        weight = np.where(self.on, weight, 0)
        total = sum(np.bincount(k, f * weight * value, self.size) for k, f in self.corners)
        variance = sum(np.bincount(k, f ** 2 * weight, self.size) for k, f in self.corners)
        width = DETECT_SMOOTH / SCENE_STEP
        # The variance is smoothed with the square of the kernel, a Gaussian
        # narrower by sqrt(2) with this integral.
        total = gaussian_filter(total.reshape(self.shape), (0, width, width))
        variance = gaussian_filter(variance.reshape(self.shape), (0, *[width / np.sqrt(2)] * 2))
        variance = variance / (4 * np.pi * width ** 2)
        # each bin, for a line; all together, for a faint continuum
        total = np.concatenate([total, total.sum(axis=0, keepdims=True)])
        variance = np.concatenate([variance, variance.sum(axis=0, keepdims=True)])
        light = (total > DETECT * np.sqrt(np.maximum(variance, 1e-300))).any(axis=0)
        if light.any():
            light = distance_transform_edt(~light) * SCENE_STEP <= DETECT_GROW
        position = self.corners[0][0] % (self.shape[1] * self.shape[2])
        self.on = self.on & light.ravel()[position]


def _fit(s, scene, weight, n_exp, ny, smooth, start=None, max_iter=2000, tol=1e-6):
    """Weighted least squares for the image and the row offsets, by
    preconditioned conjugate gradients from *start*. Returns ``(offsets,
    model, solution)``. Stopped after 200 iterations the offsets still held 1
    to 3% of a source's flux in simulated dithers; after 1000 they did not
    change any more."""
    index = s['exposure'] * ny + s['row']
    factor = s['factor']

    def smoothed(u):
        u = u.reshape(n_exp, ny).copy()
        for amp in _amplifiers(ny):         # 'reflect' keeps the filter symmetric
            u[:, amp] = gaussian_filter1d(u[:, amp], smooth, axis=1, mode='reflect')
        return u.ravel()

    def model(image, u):
        return scene.at_samples(image) + factor * smoothed(u)[index]

    def transpose(value):
        value = weight * value
        return scene.transpose(value), smoothed(np.bincount(index, factor * value, n_exp * ny))

    # Independent values smoothed by a Gaussian keep 1 / (2 sqrt(pi) smooth)
    # of their variance: this ridge gives the smoothed offsets PRIOR's rms.
    ridge_u = 1 / (2 * np.sqrt(np.pi) * smooth * PRIOR ** 2)
    typical = np.median(weight)
    ridge_p = 1e-6 * typical                # pixels of the image without samples
    pre_p = 1 / np.maximum(scene.transpose(weight), 1e-3 * typical)
    pre_u = 1 / (smoothed(np.bincount(index, weight * factor ** 2, n_exp * ny)) + ridge_u)
    gp, gu = transpose(s['value'])
    first = gp @ (pre_p * gp) + gu @ (pre_u * gu)
    p, u = start if start is not None else (np.zeros(scene.size), np.zeros(n_exp * ny))
    gp, gu = transpose(s['value'] - model(p, u))
    gp, gu = gp - ridge_p * p, gu - ridge_u * u
    zp, zu = pre_p * gp, pre_u * gu
    dp, du = zp, zu
    norm = gp @ zp + gu @ zu
    for _ in range(max_iter):
        if norm <= tol ** 2 * first:
            break
        ap, au = transpose(model(dp, du))
        ap, au = ap + ridge_p * dp, au + ridge_u * du
        step = norm / (dp @ ap + du @ au)
        p, u = p + step * dp, u + step * du
        gp, gu = gp - step * ap, gu - step * au
        zp, zu = pre_p * gp, pre_u * gu
        norm, last = gp @ zp + gu @ zu, norm
        dp, du = zp + norm / last * dp, zu + norm / last * du
    return smoothed(u).reshape(n_exp, ny), model(p, u), (p, u)


def solve(exposures, ny, smooth=2.0, n_clip=2):
    """The drift of the exposures of one disperser and detector, in DN/s.

    *exposures* is a list of ``samples``; returns one row of *ny* offsets per
    exposure.
    """
    s = {key: np.concatenate([e[key] for e in exposures]) for key in exposures[0]}
    s['exposure'] = np.repeat(np.arange(len(exposures)), [len(e['row']) for e in exposures])
    if not len(s['row']):
        return np.zeros((len(exposures), ny))
    scene = _Scene(s)
    weight = 1 / s['err'] ** 2
    offsets, model, start = _fit(s, scene, weight, len(exposures), ny, smooth)
    scene.keep_light(s['value'] - offsets[s['exposure'], s['row']] * s['factor'], weight)
    offsets, model, start = _fit(s, scene, weight, len(exposures), ny, smooth, start)
    for _ in range(n_clip):
        bad = np.abs(s['value'] - model) > CLIP * s['err']
        offsets, model, start = _fit(s, scene, np.where(bad, 1e-6, 1) * weight,
                                     len(exposures), ny, smooth, start)
    return offsets
