"""crreject: cosmic-ray flags for the exposures of one visit and filter.

An ACS/WFC exposure is a single CCD read and carries every cosmic ray that hit
it (1.5 to 3 percent of pixels per 1000 s); HST visits often have only two to
four exposures per filter. This step uses the tool built for that regime,
AstroDrizzle's rejection sequence (``drizzlepac``):

    drizzle each exposure separately -> median with ``minmed`` -> blot the
    median back to each exposure -> flag pixels that exceed it (``driz_cr``)

and nothing else of AstroDrizzle: no final combination. ``minmed`` takes the
minimum instead of the median where only two or three exposures overlap and
one stands out, which is what makes two-exposure rejection work at all.

The exposures must share a WCS frame good to a small fraction of a pixel;
within one visit HST's guiding provides that. AstroDrizzle is given copies in
the calibration program's own form (``hst/native.py``) in a private
directory, every detector file of the visit at once. Only the resulting
cosmic-ray flags return to the canonical files: HST ``DQ`` bit 4096 in
``DQ_HST``, and with it ``JUMP_DET`` and ``DO_NOT_USE`` in ``DQ``. A re-run
replaces the flags. The flags are read from the mask files ``driz_cr``
writes: AstroDrizzle itself puts the bit into its inputs only during the
final drizzle, which is not run here.

Leveling. The exposures of a visit are compared with their median. A light
pattern that belongs to one exposure (scattered earthlight on a third of the
WFC3/IR detector, up to 0.5 e-/s over a background of 0.8) stands above that
median over its whole area, and the comparison flags pixels all across it:
3.5 percent of one F140W exposure, against 0.4 percent of a clean exposure of
the same visit. So each copy gets a coarse 2-D background fitted in large
boxes (``level_*``; only unusable pixels masked, since a CCD exposure is
still covered in cosmic rays) and the fit minus its median subtracted: the
copy is level and still at its own counts, which the noise model needs.

A single exposure. An ACS/WFC exposure that is alone in its visit has nothing
to compare with and is cleaned from its own pixels with L.A.Cosmic (van
Dokkum 2001; ``astroscrappy``): a pixel is flagged where the Laplacian of
the image stands above the noise by ``single_sigclip`` and above the fine
structure of a real source by ``single_objlim``. Measured against the flags
of four-exposure visits on the same pixels (two COSMOS F814W exposures): at
the method's usual contrast limit of 5 it flags the core of three stars in
four, since ACS/WFC undersamples a star; at the shipped 10, with one pixel of
growth, almost none, with 85 to 92 percent of the cosmic-ray flux caught and
0.1 to 0.2 percent of pixels left with a hit above 5 sigma. A single exposure
cannot be cleaned as well as a visit; where it overlaps others the outlier
pass of the combine removes the rest. A lone WFC3/IR exposure is stamped
and left as it is: its ramp fit has rejected cosmic rays already.

A step that finds no cosmic ray on a CCD exposure has failed, and raises
instead of stamping the files.

Thresholds (``[<instrument>.crreject]``): ACS/WFC uses the values of the
legacy surveys and the AstroDrizzle defaults; WFC3/IR looser ones, because
its ramp fit has removed most hits and its undersampled stellar cores are
easily mistaken for cosmic rays.
"""

import os
import shutil
import sys
import tempfile
from contextlib import contextmanager

import numpy as np
from astropy.io import fits

from campfire_pipeline.common import cfp
from campfire_pipeline.common.io import log
from campfire_pipeline.hst import native
from campfire_pipeline.hst.constants import CAMERAS

CR_BIT = 4096


@contextmanager
def _output_to(path):
    """Send everything written to standard output and error to *path* for the
    duration of the block, at the file-descriptor level, so that it also
    catches what a library prints from C or through its own log handlers."""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.flush()
        except Exception:
            pass
    saved = os.dup(1), os.dup(2)
    try:
        with open(path, 'w') as f:
            os.dup2(f.fileno(), 1)
            os.dup2(f.fileno(), 2)
            try:
                yield
            finally:
                for stream in (sys.stdout, sys.stderr):
                    try:
                        stream.flush()
                    except Exception:
                        pass
                os.dup2(saved[0], 1)
                os.dup2(saved[1], 2)
    finally:
        os.close(saved[0])
        os.close(saved[1])


def _camera(path):
    return CAMERAS[str(fits.getval(path, 'CFINSTR', 0)).strip().lower()]


def _unusable(dq, camera):
    """Pixels a tool must not use. A cosmic-ray bit of an earlier run is not
    a reason: this run sets it again."""
    dq = np.asarray(dq).astype(np.int64)
    return (dq & ~np.int64(camera.tolerated_bits | CR_BIT)) != 0


def level_background(copy, camera, params):
    """Take the shape of the background out of a native copy, keeping its
    level (see the module docstring)."""
    if not params.get('level', True):
        return
    from campfire_pipeline.imaging.bkgsub import SubtractBackground

    size = params['level_filter_size']
    fitter = SubtractBackground(
        bg_box_size=int(params['level_box_size']),
        bg_filter_size=tuple(size) if isinstance(size, list) else size,
        bg_sigma=params['level_sigma'],
        bg_exclude_percentile=params['level_exclude_percentile'],
        bg_reject=False)
    with fits.open(copy, mode='update', memmap=False) as hdul:
        sci = np.asarray(hdul['SCI'].data, dtype=np.float64)
        bad = _unusable(hdul['DQ'].data, camera) | ~np.isfinite(sci)
        if (~bad).sum() < 100:
            return
        model = fitter.estimate_background(sci, bad).background
        shape = model - float(np.median(model[~bad]))
        hdul['SCI'].data = (sci - shape).astype(np.float32)


def _stamp(value):
    return dict(cfp.format(keyset=cfp.HST, CFP_CR=value))


def crreject_visit(files, step_config, overwrite=False, hold=()):
    """Flag cosmic rays in the detector files of one visit and filter (at
    least two exposures). Files in *hold* are compared with and not written.
    Returns ``{path: flagged pixel count}`` of the files written."""
    files = sorted(files)
    camera = _camera(files[0])
    exposures = {os.path.basename(f).rsplit('_', 1)[0] for f in files}
    if len(exposures) < 2:
        raise ValueError(
            'crreject_visit needs at least two exposures; a single exposure '
            'is cleaned from its own pixels (crreject_single)')
    from drizzlepac import astrodrizzle

    params = step_config
    work = tempfile.mkdtemp(prefix='.crrej_', dir=os.path.dirname(files[0]))
    cwd = os.getcwd()
    result = {}
    try:
        copies = {}
        for f in files:
            copies[f] = native.write_native(f, work)
            level_background(copies[f], camera, params)
        names = [os.path.basename(c) for c in copies.values()]
        os.chdir(work)
        # AstroDrizzle prints several hundred lines per visit. They go to a
        # file in the work directory; its end is shown only if the run fails.
        adz_log = os.path.join(work, 'astrodrizzle_output.txt')
        try:
            with _output_to(adz_log):
                astrodrizzle.AstroDrizzle(
                    # clean=False: the cosmic-ray masks are the product; the
                    # whole work directory is removed below
                    names, output='crrej', build=False, preserve=False,
                    clean=False, context=False, num_cores=1, updatewcs=False,
                    resetbits=CR_BIT, crbit=CR_BIT,
                    static=True, skysub=True, skymethod='localmin',
                    driz_separate=True, driz_sep_bits=camera.tolerated_bits,
                    median=True, combine_type=params['combine_type'],
                    combine_nsigma=params['combine_nsigma'],
                    combine_grow=int(params['combine_grow']),
                    blot=True, driz_cr=True, driz_cr_corr=False,
                    driz_cr_snr=params['driz_cr_snr'],
                    driz_cr_scale=params['driz_cr_scale'],
                    driz_cr_grow=int(params['driz_cr_grow']),
                    driz_cr_ctegrow=int(params['driz_cr_ctegrow']),
                    driz_combine=False,
                )
        except Exception as e:
            tail = ''
            if os.path.exists(adz_log):
                with open(adz_log, errors='replace') as f:
                    tail = f.read()[-3000:]
            raise RuntimeError(
                f'crreject: AstroDrizzle failed on {names}: {e}\n'
                f'--- end of its output ---\n{tail}') from e
        finally:
            os.chdir(cwd)

        masks = {}
        for f, copy in copies.items():
            # driz_cr writes 1 where a pixel passed and 0 where it rejected
            stem = os.path.basename(copy).rsplit('_', 1)[0]
            mask_file = os.path.join(work, f'{stem}_sci1_crmask.fits')
            if not os.path.exists(mask_file):
                raise RuntimeError(
                    f'crreject: AstroDrizzle left no cosmic-ray mask for '
                    f'{os.path.basename(f)}')
            masks[f] = fits.getdata(mask_file) == 0
        # An ACS/WFC exposure of any length has cosmic rays. Finding none
        # means the rejection did not run as intended.
        if camera.token == 'acswfc':
            empty = [os.path.basename(f) for f, m in masks.items()
                     if not m.any()]
            if empty:
                raise RuntimeError(
                    f'crreject: no cosmic rays flagged in {empty}; refusing '
                    f'to stamp CFP_CR on a result that cannot be right')
        for f in files:
            if f in hold:
                continue
            frac = float(masks[f].mean())
            result[f] = native.set_native_bit(
                f, CR_BIT, masks[f], header_updates=_stamp(
                    f"adz n={len(exposures)} snr={params['driz_cr_snr']} "
                    f"scale={params['driz_cr_scale']} frac={frac:.4f}"))
            log(f'crreject: {os.path.basename(f)} flagged {result[f]} px '
                f'({100 * frac:.2f}%)')
    finally:
        os.chdir(cwd)
        shutil.rmtree(work, ignore_errors=True)
    return result


def single_exposure_mask(canonical, params):
    """Cosmic-ray mask of one CCD detector file from its own pixels
    (L.A.Cosmic; see the module docstring)."""
    import astroscrappy

    camera = _camera(canonical)
    work = tempfile.mkdtemp(prefix='.crrej_', dir=os.path.dirname(canonical))
    try:
        with fits.open(native.write_native(canonical, work),
                       memmap=False) as hdul:
            primary = hdul[0].header
            noise = [float(primary[k]) for k in (
                'READNSEA', 'READNSEB', 'READNSEC', 'READNSED')
                if primary.get(k)]
            sci = np.asarray(hdul['SCI'].data, dtype=np.float32)
            bad = _unusable(hdul['DQ'].data, camera) | ~np.isfinite(sci)
    finally:
        shutil.rmtree(work, ignore_errors=True)
    found, _ = astroscrappy.detect_cosmics(
        sci, inmask=bad, gain=1.0,
        readnoise=float(np.mean(noise)) if noise else 5.0, satlevel=1e30,
        sigclip=float(params['single_sigclip']),
        sigfrac=float(params['single_sigfrac']),
        objlim=float(params['single_objlim']),
        niter=int(params['single_niter']),
        # fsmode 'median' is the method as published. The variant for
        # undersampled images ('convolve') caught 3 to 7 percent of the
        # cosmic rays on ACS/WFC at any contrast limit tried.
        sepmed=True, cleantype='meanmask', fsmode='median', verbose=False)
    grow = int(params['single_grow'])
    if grow > 0:
        from scipy.ndimage import binary_dilation
        found = binary_dilation(found, iterations=grow)
    return found & ~bad


def crreject_single(canonical, step_config, overwrite=False):
    """Flag cosmic rays in a CCD detector file whose exposure is alone in
    its visit. Returns the number of flagged pixels."""
    params = step_config
    mask = single_exposure_mask(canonical, params)
    if not mask.any():
        raise RuntimeError(
            f'crreject: no cosmic rays flagged in '
            f'{os.path.basename(canonical)}; refusing to stamp CFP_CR on a '
            f'result that cannot be right')
    frac = float(mask.mean())
    n = native.set_native_bit(canonical, CR_BIT, mask, header_updates=_stamp(
        f"lacosmic n=1 sigclip={float(params['single_sigclip']):g} "
        f"objlim={float(params['single_objlim']):g} frac={frac:.4f}"))
    log(f'crreject: {os.path.basename(canonical)} alone in its visit: '
        f'flagged {n} px ({100 * frac:.2f}%) from its own pixels')
    return n


def crreject_step(files, step_config=None, overwrite=False, status=None,
                  field=None, hold=()):
    """The step for one visit and filter: *files* are its detector files.
    Those in *hold* were processed under another config and could not be
    remade (``imaging/orchestrate.held_exposures``): they are compared with
    and left as they are."""
    exposures = {os.path.basename(f).rsplit('_', 1)[0] for f in files}
    if len(exposures) >= 2:
        return crreject_visit(files, step_config, overwrite=overwrite,
                              hold=frozenset(hold))
    files = [f for f in files if f not in hold]
    if files and _camera(files[0]).token == 'wfc3ir':
        # nothing to compare with, and the ramp fit has rejected cosmic rays;
        # the combine's outlier pass sees it where it overlaps others
        # a stamp and nothing else: the ramp fit's own flags stay
        for f in files:
            with fits.open(f, mode='update', memmap=False) as hdul:
                hdul[0].header.update(_stamp('none n=1 (ramp fit only)'))
            log(f'crreject: {os.path.basename(f)} alone in its visit: '
                f'left to its ramp fit')
        return {f: 0 for f in files}
    return {f: crreject_single(f, step_config, overwrite=overwrite)
            for f in files}
