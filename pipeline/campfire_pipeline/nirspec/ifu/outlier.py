"""Outlier rejection for IFU exposures by comparison with a model cube.

Why not the stock step. Since jwst 1.11 the IFU ``outlier_detection`` works
on detector pixels alone: it takes the minimum over exposures of each
pixel's difference from its neighbors and flags the top fraction of a
percent. The same pixels are therefore flagged in every exposure, and a
cosmic ray or a pixel that misbehaves in one exposure cannot be caught. On
Abell2744-QSO1a (PID 5015, 14 dithers) 60 to 83% of the >5 sigma deviant
sky pixels were transient, and the stock step caught 2 to 4% of them. (The
pipeline dropped its earlier cube-based method because of a transform error
since fixed in the reference files, not because the method cannot work.)

What this does, as for imaging. A cube is built from all dithers; each
exposure is predicted from it ("blotted") by interpolating the cube at the
sky position and wavelength of every detector pixel; and a pixel is flagged
where the data differ from the prediction by more than
``snr * ERR + gradient_scale * |local gradient of the prediction|``.
Neighbors of flagged pixels are tested at a lower threshold, since the
deviations are often a few pixels wide. A pixel flagged in more than half
of its exposures (and at least three) is flagged in all of them.

It runs twice. The first pass only cleans the model: its flags are used to
build a second cube and are then discarded. The second pass starts again
from the unflagged data and the cleaner model.

Three things were needed beyond the plain comparison, each found on data:

* **Noisy pixels.** ``cube_build``'s drizzle does not weight by variance,
  so one pixel with several times its neighbors' read noise puts a spike
  in the cube that is within its own error bar and passes the test. Pixels
  whose read noise exceeds ``noisy_clip`` times the local median are
  dropped. Read noise only: the total error would flag photon noise on a
  bright source (it removed 14% of a star's core pixels).
* **Bright sources.** The cube cannot predict an undersampled bright core:
  on a star (J1757132, PID 3399, peak S/N 560 per voxel) the data are 1.5
  to 2 times the prediction at the core, 80% of the brightest pixels were
  flagged and the flux fell to 0.83. Where the model's source signal
  (prediction minus its median at that wavelength) exceeds ``guard`` times
  the pixel's error, the comparison is not made. Outliers on a bright core
  are therefore not rejected.
* **No guard in the first pass.** With few dithers an artifact bright
  enough to survive into the first model would be read as a source and
  protected; the first pass therefore tests every pixel, and any source
  pixel it wrongly flags comes back in the second.

How it scales with dithers (QSO1a, flags recovered relative to 14
dithers): 95% (G395H) / 88% (prism) at 8, 86% / 73% at 4, 76% / 61% at 2.
"""

import numpy as np
from astropy.io import fits
from astropy.wcs import WCS
from scipy import ndimage


class ModelCube:
    """A cube to predict exposures from (linear wavelength axis only)."""

    def __init__(self, data, celestial, crval3, cdelt3, crpix3):
        self.filled = np.nan_to_num(data).astype(np.float32)
        self.covered = np.isfinite(data).astype(np.float32)
        self.celestial = celestial
        self.crval3, self.cdelt3, self.crpix3 = crval3, cdelt3, crpix3

    @classmethod
    def read(cls, path):
        with fits.open(path) as hdul:
            header = hdul['SCI'].header
            if not header.get('CTYPE3', 'WAVE').strip().startswith('WAVE') or 'CDELT3' not in header:
                raise ValueError(f"{path}: the model cube needs a linear wavelength axis")
            return cls(hdul['SCI'].data, WCS(header).celestial,
                       header['CRVAL3'], header['CDELT3'], header['CRPIX3'])

    def blot(self, ra, dec, lam, min_coverage=0.9):
        """The cube at the sky positions and wavelengths of detector pixels.

        Trilinear interpolation. NaN where the inputs are NaN or less than
        *min_coverage* of the interpolation weight falls on filled voxels.
        """
        out = np.full(np.shape(ra), np.nan, np.float32)
        ok = np.isfinite(ra) & np.isfinite(dec) & np.isfinite(lam)
        if not ok.any():
            return out
        cx, cy = self.celestial.all_world2pix(ra[ok], dec[ok], 0)
        cz = (lam[ok] - self.crval3) / self.cdelt3 + self.crpix3 - 1
        coords = [cz, cy, cx]
        value = ndimage.map_coordinates(self.filled, coords, order=1, mode='constant', cval=0)
        cover = ndimage.map_coordinates(self.covered, coords, order=1, mode='constant', cval=0)
        out[ok] = np.where(cover > min_coverage, value / np.maximum(cover, 1e-6), np.nan)
        return out


def neighbor_gradient(image):
    """Largest absolute difference between each pixel and its 4 neighbors."""
    p = np.pad(image, 1, constant_values=np.nan)
    diffs = np.stack([p[1:-1, 2:], p[1:-1, :-2], p[2:, 1:-1], p[:-2, 1:-1]]) - image
    with np.errstate(invalid='ignore'):
        diffs = np.abs(diffs)
    return np.nan_to_num(np.fmax.reduce(diffs, axis=0))


def local_median(image, size=5):
    """Median of the finite values in a *size* x *size* box around each pixel."""
    half = size // 2
    p = np.pad(image, half, constant_values=np.nan)
    ny, nx = image.shape
    stack = np.stack([p[i:i + ny, j:j + nx] for i in range(size) for j in range(size)])
    with np.errstate(all='ignore'):
        return np.nanmedian(stack, axis=0)


def source_signal(blot, lam, use, nbins=200):
    """*blot* minus its median at each wavelength: the model's source light."""
    out = np.zeros(blot.shape, np.float32)
    if use.sum() < nbins:
        return out
    edges = np.quantile(lam[use], np.linspace(0, 1, nbins + 1))
    idx = np.clip(np.digitize(lam[use], edges) - 1, 0, nbins - 1)
    values = blot[use]
    sky = np.array([np.median(values[idx == i]) if (idx == i).any() else np.nan
                    for i in range(nbins)])
    good = np.isfinite(sky)
    centers = 0.5 * (edges[1:] + edges[:-1])
    out[use] = values - np.interp(lam[use], centers[good], sky[good])
    return out


def flag_exposure(sci, err, rnoise, blot, lam, snr=4.0, snr_neighbor=3.0,
                  gradient_scale=1.0, noisy_clip=3.0, guard=3.0):
    """Outliers of one exposure against its prediction.

    Parameters
    ----------
    sci, err, rnoise : 2D arrays
        Calibrated frame, its total error and its read-noise error.
    blot : 2D array
        The model cube at each pixel (``ModelCube.blot``).
    lam : 2D array
        Wavelength of each pixel.
    snr, snr_neighbor : float
        Thresholds for a pixel and for the neighbors of a flagged pixel
        (0 turns the neighbor test off).
    gradient_scale : float
        Tolerance for the model's own structure.
    noisy_clip : float
        Read noise above this many local medians is flagged (0 = off).
    guard : float
        No comparison where the model's source signal exceeds this many
        errors, grown by a pixel (0 = compare everywhere).

    Returns ``(flag, valid)``: flagged pixels, and the pixels that had data.
    """
    with np.errstate(invalid='ignore'):
        valid = np.isfinite(sci) & np.isfinite(err) & (err > 0)
        compare = valid & np.isfinite(blot)
        if guard > 0:
            src = source_signal(blot, lam, compare & np.isfinite(lam))
            compare &= ~ndimage.binary_dilation(src > guard * err, structure=np.ones((3, 3), bool))
        deviation = np.abs(sci - blot)
        tolerance = gradient_scale * neighbor_gradient(blot)
        flag = compare & (deviation > snr * err + tolerance)
        if snr_neighbor > 0 and flag.any():
            near = ndimage.binary_dilation(flag, structure=np.ones((3, 3), bool))
            flag |= compare & near & (deviation > snr_neighbor * err + tolerance)
        if noisy_clip > 0:
            rn = np.where(valid, rnoise, np.nan)
            flag |= valid & (rn > noisy_clip * local_median(rn))
    return flag, valid


def persistent(flags, valids, min_exposures=3):
    """Pixels flagged in more than half of the exposures that have them.

    *flags* and *valids* are stacks (exposure, y, x) for one detector.
    """
    k, n = np.sum(flags, axis=0), np.sum(valids, axis=0)
    return (k > n / 2) & (k >= min_exposures)


def flag_file(cal_file, cube_file, guard, snr=4.0, snr_neighbor=3.0, gradient_scale=1.0,
              noisy_clip=3.0):
    """``flag_exposure`` for a calibrated frame on disk against a cube file."""
    from stdatamodels.jwst import datamodels
    from campfire_pipeline.nirspec.ifu.geometry import detector_sky

    with datamodels.open(cal_file) as model:
        _, ra, dec, lam = detector_sky(model)
    # No cube (too few dithers to predict from): only the noisy-pixel cut.
    blot = (ModelCube.read(cube_file).blot(ra, dec, lam) if cube_file
            else np.full(lam.shape, np.nan, np.float32))
    with fits.open(cal_file) as hdul:
        sci, err = hdul['SCI'].data, hdul['ERR'].data
        rnoise = np.sqrt(hdul['VAR_RNOISE'].data)
    flag, valid = flag_exposure(sci, err, rnoise, blot, lam, snr=snr, snr_neighbor=snr_neighbor,
                                gradient_scale=gradient_scale, noisy_clip=noisy_clip,
                                guard=guard)
    return np.packbits(flag), np.packbits(valid), flag.shape


def flag_group(cal_files, cube_file, settings, guard, n_processes=1):
    """Flags for the exposures of one disperser, persistent pixels included.

    Returns ``{cal file: bool array}`` and a dict of statistics.
    """
    from campfire_pipeline.common.parallel import dispatch

    results = dispatch(flag_file, cal_files, n_processes=n_processes, cube_file=cube_file,
                       guard=guard, snr=settings['snr'], snr_neighbor=settings['snr_neighbor'],
                       gradient_scale=settings['gradient_scale'],
                       noisy_clip=settings['noisy_clip'])
    unpack = lambda bits, shape: np.unpackbits(bits)[:shape[0] * shape[1]].reshape(shape).astype(bool)
    flags = {f: unpack(r[0], r[2]) for f, r in zip(cal_files, results)}
    valids = {f: unpack(r[1], r[2]) for f, r in zip(cal_files, results)}
    n_persistent = 0
    by_detector = {}
    for f in cal_files:
        by_detector.setdefault(fits.getval(f, 'DETECTOR'), []).append(f)
    for files in by_detector.values():
        pers = persistent(np.array([flags[f] for f in files]), np.array([valids[f] for f in files]),
                          min_exposures=settings['persistent_min_exposures'])
        n_persistent += int(pers.sum())
        for f in files:
            flags[f] |= pers & valids[f]
    n_valid = sum(int(v.sum()) for v in valids.values())
    stats = {'fraction': sum(int(v.sum()) for v in flags.values()) / max(n_valid, 1),
             'persistent': n_persistent}
    return flags, stats
