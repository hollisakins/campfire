"""IFU stage 2: rate files to calibrated detector frames ready for a cube.

For each rate file:

1. ``Spec2Pipeline`` with its per-exposure ``cube_build`` and ``extract_1d``
   skipped (neither feeds stage 3). An exposure whose disperser puts no
   light on the detector (the prism on NRS2) is skipped. The reference
   files are downloaded before the workers start, and an exposure that
   fails stops the stage once the others are done: a cube with exposures
   missing looks like any other. A rerun calibrates only what is missing.
2. **Masks.** Failed-open shutter pixels, which ``msa_flagging`` marks but
   leaves in, are grown and set ``DO_NOT_USE``; so are the outer pixels of
   each slice, where the flat and the slice-edge losses are least certain.
   On QSO1a (PID 5015) this removed the bright streaks the failed-open
   shutters left in the cube.

Then, once for the observation:

3. **Source mask** (``sourcemask.py``), from the field's imaging, the
   observation's targets and a quick image of the IFU data, and the offset
   of the IFU WCS from the imaging.
4. **Astrometry.** The WCS of every frame is corrected by that offset
   (``shift_wcs``), so everything after (the background lookup, outlier
   rejection, the cube) is in the imaging frame. Each frame records the
   correction it carries (``CFWCSDX``/``Y``), and a rerun brings it to the
   mask's.
5. **Row offsets** (``rowoffset.py``): electronic noise constant along the
   detector rows, told from light by comparing the dithers, and subtracted
   from the calibrated frame. The offsets are kept in ``CFROWOFF`` (DN/s per
   row) and each pixel's calibration factor in ``CFCALFAC``, so a rerun with
   a new mask puts them back first. Skipped with ``row_offsets = false``.
6. **Per-slice background offset** (``slicebg.py``) with sources masked,
   subtracted from each frame: a fixed pattern measured from every exposure
   of a disperser and detector, then each exposure's own offset. The model
   is kept in the ``CFSLCBG`` extension and the pixels masked as sources in
   ``CFSRCMSK``, so a rerun with a new mask first puts the old model back.
   Skipped with ``slice_background = false``; steps 3 to 5 still run.

Steps 2 and 4 to 6 edit the ``_cal.fits`` in place and stamp it (``CFIFUMSK``,
``CFROWOFF``, ``CFSLCBG``); Spec2 is not rerun on a stamped file unless ``overwrite`` is set; the
row offsets and background of every frame are redone whenever one frame lacks
them or the mask or a WCS correction changes, because they use what is fixed
across the exposures.
"""

import os

import numpy as np
from astropy.io import fits

from campfire_pipeline.common.io import log
from campfire_pipeline.nirspec.ifu import rowoffset, slicebg, sourcemask


def flag_bad_regions(dq, in_slice, failed_open_grow, slice_edge):
    """Pixels to drop: grown failed-open shutters and the edges of slices.

    *in_slice* is True where the frame has a wavelength. The slice edge is
    taken across the slice (detector rows).
    """
    from scipy.ndimage import binary_dilation, binary_erosion
    from stdatamodels.jwst.datamodels import dqflags

    bad = (dq & dqflags.pixel['MSA_FAILED_OPEN']) > 0
    if failed_open_grow > 0 and bad.any():
        bad = binary_dilation(bad, iterations=int(failed_open_grow))
    if slice_edge > 0:
        core = binary_erosion(in_slice, structure=np.ones((2 * int(slice_edge) + 1, 1), bool))
        bad = bad | (in_slice & ~core)
    return bad


def run_spec2_single(rate_file, failed_open_grow=2, slice_edge=2, overwrite=False):
    """Calibrate one rate file and apply the stage 2 masks.

    Returns the ``_cal.fits`` path, or None when the exposure has no data on
    its detector.
    """
    from stdatamodels.jwst.datamodels import dqflags

    cal_file = rate_file.replace('_rate.fits', '_cal.fits')
    workspace = os.path.dirname(rate_file)
    if overwrite or not os.path.exists(cal_file):
        from jwst.assign_wcs.util import NoDataOnDetectorError
        from jwst.pipeline import Spec2Pipeline
        if os.path.exists(cal_file):
            os.remove(cal_file)   # so that a failure does not leave the old one
        try:
            Spec2Pipeline.call(
                rate_file, output_dir=workspace, save_results=True,
                steps={'cube_build': {'skip': True}, 'extract_1d': {'skip': True}})
        except NoDataOnDetectorError:
            log(f"{os.path.basename(rate_file)}: no data on this detector, skipped")
            return None

    with fits.open(cal_file, mode='update') as hdul:
        if not hdul[0].header.get('CFIFUMSK', False):
            bad = flag_bad_regions(hdul['DQ'].data, np.isfinite(hdul['WAVELENGTH'].data),
                                   failed_open_grow, slice_edge)
            hdul['DQ'].data[bad] |= dqflags.pixel['DO_NOT_USE']
            for ext in ('SCI', 'ERR'):
                hdul[ext].data[bad] = np.nan
            hdul[0].header['CFIFUMSK'] = (True, 'failed-open and slice-edge pixels masked')
            hdul[0].header['CFFOGROW'] = (int(failed_open_grow), '[pix] growth of failed-open pixels')
            hdul[0].header['CFSLEDGE'] = (int(slice_edge), '[pix] slice edge masked')
    return cal_file


def _try_spec2(rate_file, **kwargs):
    """``(cal file or None, error or None)`` of one rate file, so that one
    failure does not discard the exposures that were calibrated."""
    from campfire_pipeline.common.parallel import _RetryOnIOError
    try:
        return _RetryOnIOError(run_spec2_single)(rate_file, **kwargs), None
    except Exception as e:
        import traceback
        log(f"ERROR: Spec2Pipeline FAILED for {rate_file}: {e}\n{traceback.format_exc()}")
        return None, f"{type(e).__name__}: {e}"


def calibrate(rate_files, n_processes=1, overwrite=False, **kwargs):
    """Run Spec2 and the masks on *rate_files*; returns the ``_cal.fits`` paths.

    Raises when any exposure failed, after all of them were tried.
    """
    from campfire_pipeline.common.crds_prefetch import prefetch_references
    from campfire_pipeline.common.parallel import dispatch

    pending = [f for f in rate_files
               if overwrite or not os.path.exists(f.replace('_rate.fits', '_cal.fits'))]
    if pending:
        prefetch_references(pending, 'Spec2Pipeline')
    results = dispatch(_try_spec2, rate_files, n_processes=n_processes,
                       overwrite=overwrite, **kwargs)
    failed = [f"  {os.path.basename(f)}: {error}"
              for f, (_, error) in zip(rate_files, results) if error]
    if failed:
        raise RuntimeError(
            f"{len(failed)} of {len(rate_files)} rate files failed to calibrate; run stage2 "
            "again to retry them:\n" + "\n".join(failed))
    cal_files = sorted(f for f, _ in results if f)
    log(f"{len(cal_files)} of {len(rate_files)} rate files calibrated, "
        f"{len(rate_files) - len(cal_files)} with no data on the detector")
    return cal_files


def _restored_sci(hdul):
    """SCI with any earlier per-slice model put back."""
    sci = hdul['SCI'].data
    if hdul[0].header.get('CFSLCBG', False) and 'CFSLCBG' in hdul:
        sci = sci + hdul['CFSLCBG'].data
    return sci


def _without_row_offsets(hdul):
    """SCI with any earlier per-slice model and row offsets put back."""
    sci = _restored_sci(hdul)
    if hdul[0].header.get('CFROWOFF', False) and 'CFROWOFF' in hdul:
        sci = sci + hdul['CFROWOFF'].data[:, None] * hdul['CFCALFAC'].data
    return sci


def _set_image(hdul, name, data):
    if name in hdul:
        hdul[name].data = data
    else:
        hdul.append(fits.ImageHDU(data, name=name))


def row_samples(cal_file, mask_file):
    """What the row offsets of one frame are measured on (``rowoffset.py``).

    Returns ``(odd-even term per row in DN/s, samples)``, the samples of the
    calibrated frame without its sky spectrum and odd-even term. Also stores
    the frame's calibration factor, if it has none.
    """
    slicemap, on_source, ra, dec, lam = _sky_frame(cal_file, mask_file)
    with fits.open(cal_file.replace('_cal.fits', '_rate.fits')) as hdul:
        rate = np.where(hdul['DQ'].data & 1, np.nan, hdul['SCI'].data)
        rate_err = hdul['ERR'].data
    with fits.open(cal_file, mode='update') as hdul:
        cal, err = _without_row_offsets(hdul), hdul['ERR'].data.copy()
        if 'CFCALFAC' not in hdul:
            hdul.append(fits.ImageHDU(rowoffset.calibration_factor(cal, rate, err, rate_err),
                                      name='CFCALFAC'))
        factor = hdul['CFCALFAC'].data.copy()
        lit = np.isfinite(hdul['WAVELENGTH'].data)
    good = np.isfinite(cal) & np.isfinite(lam) & (slicemap >= 0)
    use = rowoffset.usable_pixels(rate, lit, good, on_source)

    def sky_subtracted(image):
        try:
            sky = slicebg.sky_spectrum(image, lam, good & ~on_source & np.isfinite(image))
        except ValueError:
            return None
        return image - np.where(good, np.interp(lam, *sky), 0)

    residual = sky_subtracted(rate)
    if residual is None:                    # no sky: the pixels between slices only
        residual, use = rate, use & ~lit
    parity = rowoffset.odd_even(residual, use)
    residual = sky_subtracted(cal - parity[:, None] * factor)
    if residual is None:
        return parity, None
    return parity, rowoffset.samples(residual, err, factor, lam, ra, dec, slicemap, on_source)


def subtract_row_offsets(cal_file, offsets):
    """Subtract *offsets* (DN/s per row) from one calibrated frame."""
    with fits.open(cal_file, mode='update') as hdul:
        sci = _without_row_offsets(hdul)
        offsets = np.asarray(offsets, np.float32)
        hdul['SCI'].data = (sci - offsets[:, None] * hdul['CFCALFAC'].data).astype(
            hdul['SCI'].data.dtype)
        _set_image(hdul, 'CFROWOFF', offsets)
        ph = hdul[0].header
        ph['CFROWOFF'] = (True, 'row offsets subtracted')
        ph['CFROWRMS'] = (float(np.std(offsets)), '[DN/s] rms of the row offsets')
        ph['CFSLCBG'] = False       # the per-slice model was put back


def correct_row_offsets(cal_files, mask_file, smooth, n_processes=1):
    """Measure and subtract the row offsets of every frame (``rowoffset.py``)."""
    from campfire_pipeline.common.parallel import dispatch

    for key, group in group_by_detector(cal_files).items():
        measured = dispatch(row_samples, group, n_processes=n_processes, mask_file=mask_file)
        ny = len(measured[0][0])
        drift = np.zeros((len(group), ny))
        if len(group) >= rowoffset.MIN_EXPOSURES and all(m[1] is not None for m in measured):
            drift = rowoffset.solve([m[1] for m in measured], ny, smooth=smooth)
        else:
            log(f"{' '.join(key)}: odd-even row offsets only (the drift needs sky and "
                f"{rowoffset.MIN_EXPOSURES} exposures)")
        for f, (parity, _), d in zip(group, measured, drift):
            subtract_row_offsets(f, parity + d)
            log(f"{os.path.basename(f)}: row offsets, odd-even up to {np.abs(parity).max():.1e}, "
                f"drift rms {np.std(d):.1e} DN/s")


def exposure_samples(cal_file, wave_range=None):
    """Row samples of one calibrated frame for the quick white-light image.

    Returns ``(ra, dec, value, ra_all, dec_all)``: samples within
    *wave_range* (all wavelengths when None, or when the exposure does not
    reach the range), and the positions of every row whatever its coverage.
    """
    from stdatamodels.jwst import datamodels
    from campfire_pipeline.nirspec.ifu.geometry import detector_sky

    with datamodels.open(cal_file) as model:
        slicemap, ra, dec, lam = detector_sky(model)
    with fits.open(cal_file) as hdul:
        sci = _restored_sci(hdul)
    use = np.isfinite(sci) & np.isfinite(lam) & (slicemap >= 0)
    try:
        centers, values = slicebg.sky_spectrum(sci, lam, use)
    except ValueError:
        return tuple(np.empty(0) for _ in range(5))
    residual = np.where(use, sci - np.interp(lam, centers, values), np.nan)
    ra_all, dec_all, _ = sourcemask.row_samples(residual, slicemap, ra, dec)
    if wave_range is not None:
        residual = np.where((lam >= wave_range[0]) & (lam <= wave_range[1]), residual, np.nan)
    r, d, v = sourcemask.row_samples(residual, slicemap, ra, dec)
    return r, d, v, ra_all, dec_all


def wcs_correction(cal_file):
    """``(east, north)`` arcsec correction the frame's WCS carries."""
    h = fits.getheader(cal_file)
    return float(h.get('CFWCSDX', 0.0)), float(h.get('CFWCSDY', 0.0))


def shift_wcs(cal_file, east, north):
    """Bring the frame's WCS correction to (*east*, *north*) arcsec.

    The difference from the correction it already carries is added to the
    sky coordinates the WCS gives, after the last transform (``world``):
    a 0.3 arcsec shift across a 3 arcsec field is a translation in RA and
    Dec to far better than a milliarcsecond. Wavelengths do not change.
    Returns True if the file was changed.
    """
    from astropy.modeling.models import Identity, Shift
    from stdatamodels.jwst import datamodels

    have_e, have_n = wcs_correction(cal_file)
    d_east, d_north = east - have_e, north - have_n
    if abs(d_east) < 1e-6 and abs(d_north) < 1e-6:
        return False
    with datamodels.open(cal_file) as model:
        wcs = model.meta.wcs
        frames = wcs.available_frames
        last = wcs.get_transform(frames[-2], frames[-1])
        dec0 = np.radians(model.meta.wcsinfo.dec_ref)
        d_ra = d_east / 3600 / np.cos(dec0)
        wcs.set_transform(frames[-2], frames[-1],
                          last | (Shift(d_ra) & Shift(d_north / 3600) & Identity(1)))
        model.meta.wcs = wcs
        model.save(cal_file)
    with fits.open(cal_file, mode='update') as hdul:
        hdul[0].header['CFWCSDX'] = (east, '[arcsec] correction to the IFU WCS, east')
        hdul[0].header['CFWCSDY'] = (north, '[arcsec] correction to the IFU WCS, north')
    return True


def make_source_mask(obs, cal_files, settings, root, n_processes=1):
    """Build and write ``<obs>_srcmask.fits``. Returns its path.

    The frames are first brought to one WCS correction (the first frame's),
    so the quick image is made in a single frame.
    """
    from campfire_pipeline.common.parallel import dispatch

    filters = [f.lower() for f in settings['filters']]
    images = sourcemask.find_images(settings.get('field') or obs.field, filters, root,
                                    pixel_scale=settings['pixel_scale'], tile=settings['tile'])
    if images:
        log(f"source mask: imaging in {', '.join(f for f, _, _ in images)}")
    else:
        log(f"source mask: no imaging of field '{obs.field}' in {filters}; using "
            "the targets" + (" and the IFU data" if settings['detect_ifu'] else ""))
    prior = wcs_correction(cal_files[0])
    dispatch(shift_wcs, cal_files, n_processes=n_processes, east=prior[0], north=prior[1])
    wave_range = sourcemask.FILTER_RANGES.get(images[-1][0]) if images else None
    results = dispatch(exposure_samples, cal_files, n_processes=n_processes,
                       wave_range=wave_range)
    in_range = sum(len(r[0]) for r in results)
    if wave_range is not None and in_range < 0.3 * sum(len(r[3]) for r in results):
        # The IFU data do not reach the reference image's band: compare the
        # image with the whole wavelength range instead.
        results = dispatch(exposure_samples, cal_files, n_processes=n_processes)
    samples = {key: np.concatenate([r[i] for r in results])
               for i, key in enumerate(('ra', 'dec', 'value', 'ra_all', 'dec_all'))}
    hdul = sourcemask.build_source_mask(samples, images, obs.targets, settings, prior=prior)
    path = os.path.join(obs.workspace_dir, f'{obs.name}_srcmask.fits')
    hdul.writeto(path, overwrite=True)
    h = hdul[0].header
    how = ('set by hand' if h.get('CFSHFTMN')
           else f"correlation {h['CFSHFTC0']:.2f} -> {h['CFSHFTC1']:.2f}")
    log(f"source mask: {h['CFMSKSRC']}, {h['CFMSKFRC']:.1%} of the footprint masked, "
        f"IFU WCS off by {h['CFSHFTX']:+.3f}\" east {h['CFSHFTY']:+.3f}\" north "
        f"({how}); WCS corrected by "
        f"{h['CFWCSDX']:+.3f}\" east {h['CFWCSDY']:+.3f}\" north")
    return path


def _carries_offset(header, offset):
    """Whether a mask's correction is the one an offset set by hand asks for
    (always, when none is set)."""
    if not offset:
        return True
    return (abs(header['CFWCSDX'] + float(offset[0])) < 1e-6
            and abs(header['CFWCSDY'] + float(offset[1])) < 1e-6)


def register_frames(obs, cal_files, settings, root, n_processes=1, rebuild=False,
                    plot=False):
    """Make sure the observation has a source mask and every frame carries
    its WCS correction. Returns ``(mask_file, rebuilt, moved)``.

    The mask is built when ``rebuild`` is set, when it is missing, when it
    predates the WCS correction (no ``CFWCSDX``: it is in the IFU's own
    frame), or when its correction is not the one an ``offset`` set by hand
    asks for. Whichever stage first needs the mask builds it, and whichever
    stage runs applies its correction, so the cube is in the imaging frame
    whether or not stage 2 subtracted the per-slice background.
    """
    from campfire_pipeline.common.parallel import dispatch

    mask_file = os.path.join(obs.workspace_dir, f'{obs.name}_srcmask.fits')
    rebuilt = (rebuild or not os.path.exists(mask_file)
               or 'CFWCSDX' not in fits.getheader(mask_file)
               or not _carries_offset(fits.getheader(mask_file), (settings or {}).get('offset')))
    if rebuilt:
        # The mask is one per observation, built from every exposure.
        all_cal = sorted(f.replace('_rate.fits', '_cal.fits') for f in obs.glob('_rate.fits')
                         if os.path.exists(f.replace('_rate.fits', '_cal.fits')))
        mask_file = make_source_mask(obs, all_cal or cal_files, settings, root,
                                     n_processes=n_processes)
        if plot:
            from campfire_pipeline.nirspec.plots import plot_ifu_source_mask
            plot_ifu_source_mask(mask_file, mask_file.replace('.fits', '.pdf'),
                                 targets=obs.targets, title=f'{obs.name} source mask')
    east, north = fits.getval(mask_file, 'CFWCSDX'), fits.getval(mask_file, 'CFWCSDY')
    moved = any(dispatch(shift_wcs, cal_files, n_processes=n_processes, east=east, north=north))
    return mask_file, rebuilt, moved


def _sky_frame(cal_file, mask_file):
    """``(slicemap, on_source, ra, dec, wavelength)`` of one frame."""
    from stdatamodels.jwst import datamodels
    from campfire_pipeline.nirspec.ifu.geometry import detector_sky

    with datamodels.open(cal_file) as model:
        slicemap, ra, dec, lam = detector_sky(model)
    on_source = sourcemask.SourceMask(mask_file)(ra, dec) & (slicemap >= 0)
    return slicemap, on_source, ra, dec, lam


def _frame(cal_file, mask_file):
    """What the per-slice background needs of one frame."""
    return _sky_frame(cal_file, mask_file)[:2]


def measure_fine_medians(cal_file, mask_file, fine=8):
    """One frame's part of the fixed pattern (``slicebg.fine_medians``)."""
    slicemap, on_source = _frame(cal_file, mask_file)
    with fits.open(cal_file) as hdul:
        try:
            return slicebg.fine_medians(_restored_sci(hdul), hdul['WAVELENGTH'].data,
                                        slicemap, ~on_source, fine=fine)
        except ValueError:
            return None


def group_by_detector(cal_files):
    """``{(grating, filter, detector): [cal files]}``: frames that share a fixed pattern."""
    groups = {}
    for f in sorted(cal_files):
        h = fits.getheader(f)
        groups.setdefault((h['GRATING'], h['FILTER'], h['DETECTOR']), []).append(f)
    return groups


def subtract_slice_background(cal_file, mask_file, block=64, pattern=None, fine=8, n_pattern=0):
    """Measure and subtract the per-slice offset of one calibrated frame."""
    slicemap, on_source = _frame(cal_file, mask_file)
    with fits.open(cal_file, mode='update') as hdul:
        sci = _restored_sci(hdul)
        lam = hdul['WAVELENGTH'].data
        fixed = None if pattern is None else slicebg.pattern_image(pattern, slicemap, fine=fine)
        try:
            model, offsets = slicebg.slice_background(sci, lam, slicemap, ~on_source,
                                                      block=block, fixed=fixed)
        except ValueError as e:
            log(f"{os.path.basename(cal_file)}: no per-slice background ({e})")
            return None
        hdul['SCI'].data = (sci - model).astype(hdul['SCI'].data.dtype)
        _set_image(hdul, 'CFSLCBG', model)
        _set_image(hdul, 'CFSRCMSK', on_source.astype(np.uint8))
        rms = float(np.std(np.concatenate(list(offsets.values())))) if offsets else 0.0
        frac = float(on_source.sum() / max((slicemap >= 0).sum(), 1))
        ph = hdul[0].header
        ph['CFSLCBG'] = (True, 'per-slice background offset subtracted')
        ph['CFSLCRMS'] = (rms, 'rms of the per-slice offsets (SCI units)')
        ph['CFSLCN'] = (len(offsets), 'slices with a measured offset')
        ph['CFSLCFIX'] = (n_pattern, 'exposures in the fixed pattern (0: none)')
        ph['CFSRCFRC'] = (frac, 'fraction of slice pixels masked as source')
    log(f"{os.path.basename(cal_file)}: {len(offsets)} slices, offset rms {rms:.4f}, "
        f"{frac:.1%} of slice pixels on sources")
    return rms


def run_stage2(obs, stage_config, n_processes=1, overwrite=False, root=None):
    """Orchestrate IFU stage 2 for one observation."""
    from campfire_pipeline.common.parallel import dispatch
    from campfire_layout import campfire_root

    log(f"IFU stage 2 config for {obs.name}: {stage_config}")
    rate_files = obs.select_files(obs.glob('_rate.fits'))
    if not rate_files:
        raise RuntimeError(f"No rate files for observation {obs.name}: run stage1 first")
    cal_files = calibrate(rate_files, n_processes=n_processes, overwrite=overwrite,
                          failed_open_grow=stage_config['failed_open_grow'],
                          slice_edge=stage_config['slice_edge'])
    if not cal_files:
        return cal_files

    headers = [fits.getheader(f) for f in cal_files]
    done = all(h.get('CFSLCBG', False) for h in headers)
    rows_done = all(h.get('CFROWOFF', False) for h in headers)
    # Every frame carries the mask's WCS correction (new frames included),
    # with or without the per-slice background.
    mask_file, rebuild, moved = register_frames(
        obs, cal_files, stage_config['source_mask'], root or campfire_root(),
        n_processes=n_processes, rebuild=overwrite, plot=stage_config.get('plot', True))
    if stage_config['row_offsets'] and (rebuild or moved or not rows_done):
        correct_row_offsets(cal_files, mask_file, stage_config['row_offsets_smooth'],
                            n_processes=n_processes)
        done = False
    if not stage_config['slice_background']:
        return cal_files
    if done and not rebuild and not moved:
        return cal_files
    # The fixed pattern is shared, so one new frame means every frame is redone.
    fine = stage_config['slice_background_fine']
    patterns, rms = {}, {}
    for key, group in group_by_detector(cal_files).items():
        pattern, n_pattern = None, 0
        if fine:
            medians = [m for m in dispatch(measure_fine_medians, group, n_processes=n_processes,
                                           mask_file=mask_file, fine=fine) if m]
            if medians:
                pattern, n_pattern = slicebg.fixed_pattern(medians), len(medians)
        log(f"{' '.join(key)}: fixed pattern from {n_pattern} exposures")
        rms[' '.join(key)] = dispatch(
            subtract_slice_background, group, n_processes=n_processes, mask_file=mask_file,
            block=stage_config['slice_background_block'], pattern=pattern, fine=fine or 8,
            n_pattern=n_pattern)
        if pattern is not None:
            patterns[' '.join(key)] = pattern
    if stage_config.get('plot', True) and patterns:
        from campfire_pipeline.nirspec.plots import plot_ifu_slice_pattern
        plot_ifu_slice_pattern(patterns, {k: [r for r in v if r is not None] for k, v in rms.items()},
                               os.path.join(obs.workspace_dir, f'{obs.name}_slicebg.pdf'),
                               fine=fine, title=f'{obs.name} per-slice background')
    return cal_files
