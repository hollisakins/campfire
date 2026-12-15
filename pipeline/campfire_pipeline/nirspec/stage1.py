"""
Stage 1: Detector1Pipeline processing, background subtraction, and slit masking.
"""

import os
import shutil
import warnings
import numpy as np
from datetime import datetime
from astropy.io import fits

from campfire_pipeline.common.io import log
from campfire_pipeline.common.wcs import boundingbox_to_indices, wcs_to_dq
from campfire_pipeline.nirspec.constants import FIXED_SLIT_MASK_GROW_PX, FIXED_SLIT_NAMES


def bkgsub_done(rate_file: str) -> bool:
    """True iff the rate file's primary header has CFBKGSUB=True.

    Single source of truth for "has background subtraction been applied to
    this rate file" — replaces the older `_bkg.fits`-existence sentinel,
    which could desync from the rate file under partial reruns / crashes.
    """
    with fits.open(rate_file) as hdul:
        return bool(hdul[0].header.get('CFBKGSUB', False))


def run_stage1(obs, stage_config, n_processes=1, overwrite=False, data_dir=None, products_dir=None):
    """Orchestrate stage 1: Detector1Pipeline + background subtraction.

    Parameters
    ----------
    obs : Observation
        Observation to process.
    stage_config : dict
        Merged stage1 configuration (from get_stage_config).
    n_processes : int
        Number of parallel workers.
    overwrite : bool
        Overwrite existing products.
    data_dir, products_dir : str
        Used for workspace setup if not already done.
    """
    from campfire_pipeline.common.parallel import dispatch

    log(f"Stage 1 config for {obs.name}: {stage_config}")

    if not obs.directories_setup:
        obs.setup_workspace_directory(data_dir, products_dir, overwrite=overwrite)

    obs.discover_raw_files()
    obs.symlink_uncal_files(overwrite=overwrite)

    # select_files: honour a --grating/--filter selection (issue #446); the
    # workspace can hold uncal symlinks of other settings from earlier runs.
    uncal_files = obs.select_files(obs.glob("_uncal.fits"))
    if not overwrite:
        uncals_to_process = [os.path.basename(f) for f in uncal_files if not os.path.exists(f.replace('_uncal.fits', '_rate.fits'))]
    else: 
        uncals_to_process = [os.path.basename(f) for f in uncal_files]

    kwargs = dict(
        do_clean_flicker_noise=stage_config['do_clean_flicker_noise'],
        mask_science_regions=stage_config['mask_science_regions'],
        cleanup_uncal=stage_config['cleanup_uncal'],
        cleanup_rateints=stage_config['cleanup_rateints'],
        override_wavelength_range=stage_config.get('override_wavelength_range', {}),
        flicker_fit_method=stage_config.get('flicker_fit_method', 'median'),
        flicker_background_method=stage_config.get('flicker_background_method', 'median'),
        flicker_n_sigma=stage_config.get('flicker_n_sigma', 1.5),
    )

    # Phase 1: Run Detector1Pipeline on all uncal files
    if n_processes > 1 and uncals_to_process:
        _prefetch_detector1_references(
            [os.path.join(obs.workspace_dir, f) for f in uncals_to_process],
            mask_science_regions=stage_config['do_clean_flicker_noise'] and stage_config['mask_science_regions'],
        )
    dispatch(
        run_stage1_single_uncal,
        uncals_to_process,
        n_processes=n_processes,
        workspace_dir=obs.workspace_dir,
        **kwargs,
    )

    # Phase 2: Background subtraction on resulting rate files
    bkg_kwargs = dict(
        override_wavelength_range=stage_config.get('override_wavelength_range', {}),
        subtract_2d=stage_config.get('subtract_2d', False),
        box_size=stage_config.get('box_size', 64),
        sigma_clip=stage_config.get('sigma_clip', True),
        bkg_estimator=stage_config.get('bkg_estimator', 'median'),
        do_col_1f=stage_config.get('do_col_1f', True),
        do_row_1f=stage_config.get('do_row_1f', True),
        col_1f_method=stage_config.get('col_1f_method', 'template'),
        plot=stage_config.get('plot', True),
        save_backup=False,
    )

    # Grab all rate files (in case there are some that didn't have background subtraction run on them!)
    rates_to_subtract = obs.select_files(obs.glob("_rate.fits"))
    if not overwrite:
        rates_to_subtract = [f for f in rates_to_subtract if not bkgsub_done(f)]

    if n_processes > 1 and rates_to_subtract:
        _prefetch_crds_references(rates_to_subtract)
    if obs.manual_masks:
        from campfire_pipeline.nirspec.masks import bkgsub_with_masks
        dispatch(
            bkgsub_with_masks,
            rates_to_subtract,
            n_processes=n_processes,
            manual_masks=obs.manual_masks,
            **bkg_kwargs,
        )
    else:
        dispatch(
            subtract_background_from_rate_file,
            rates_to_subtract,
            n_processes=n_processes,
            **bkg_kwargs,
        )


def mask_wavelength_range(grating, filt, override_wavelength_range, crds_range_m):
    """The ``[blue, red]`` wavelength range (metres) the slit mask's ``assign_wcs`` takes for
    one disperser, or None to keep the CRDS one (``crds_range_m``): the configured
    ``override_wavelength_range`` (microns, per grating) when there is one, and for
    G140M/F100LP, G235M/F170LP and the H gratings with those filters
    (``EXTENDED_TRACE_GRATING_FILTERS``) the red edge raised to ``EXTENDED_MAX_WAVELENGTH_UM``
    whatever the extension setting: their first-order light past the calibrated range is on
    the detector either way (user decision 2026-11-06)."""
    from campfire_pipeline.nirspec.constants import EXTENDED_MAX_WAVELENGTH_UM, EXTENDED_TRACE_GRATING_FILTERS
    rng = override_wavelength_range.get(grating)
    extend_red = (str(grating).upper(), str(filt).upper()) in EXTENDED_TRACE_GRATING_FILTERS
    if not rng and not extend_red:
        return None
    blue, red = (rng[0] / 1e6, rng[1] / 1e6) if rng else tuple(crds_range_m)
    if extend_red:
        red = max(red, EXTENDED_MAX_WAVELENGTH_UM / 1e6)
    return [blue, red]


def _slit_selector(slitlet):
    """The key jwst's compound bounding box and slit WCS use for *slitlet*."""
    slit_id = getattr(slitlet, 'slit_id', None)
    return slitlet.name if slit_id is None else slit_id


def _open_fixed_slits(model):
    """The NIRSpec fixed slits, as the slit objects jwst builds a WCS from."""
    from jwst.assign_wcs.nirspec import get_open_fixed_slits
    return get_open_fixed_slits(model)


def mask_slits(
        input_model,
        input_dir,
        mask,
        override_wavelength_range: dict = {}
    ):
    """
    Flag pixels within science regions.

    Find pixels located within the footprints of the MOS slitlets, the
    failed-open shutters and the five fixed slits, and flag them in the
    mask, so that they do not get used.

    Adapted from jwst.clean_flicker_noise.clean_flicker_noise
    and jwst.msaflagopen.msaflag_open to extend the masks
    to cover the full traces

    Parameters
    ----------
    input_model : `~jwst.datamodels.JwstDataModel`
        Science data model.

    mask : array-like of bool
        2D input mask that will be updated. True indicates background
        pixels to be used. Slit regions will be set to False.

    Returns
    -------
    mask : array-like of bool
        2D output mask with additional flags for slit pixels
    """

    from jwst.msaflagopen.msaflagopen_step import create_reference_filename_dictionary, MSAFlagOpenStep
    from jwst.msaflagopen.msaflag_open import create_slitlets
    from jwst.assign_wcs.nirspec import generate_compound_bbox, slitlets_wcs
    from gwcs.wcs import WCS
    from jwst.assign_wcs import AssignWcsStep
    from jwst.assign_wcs.util import NoDataOnDetectorError

    filt = input_model.meta.instrument.filter
    grating = input_model.meta.instrument.grating
    filter_grating = filt + '_' + grating

    override_grating_wavelength_range = False
    # whether there is a range to set at all (the CRDS one it starts from is read below)
    if mask_wavelength_range(grating, filt, override_wavelength_range, (np.nan, np.nan)) is not None:
        import tempfile
        wavelengthrange_file = AssignWcsStep().get_reference_file(input_model, 'wavelengthrange')
        suffix = os.path.splitext(wavelengthrange_file)[1]
        tmp_fd, tmp_path = tempfile.mkstemp(suffix=suffix, prefix='wavelengthrange_')
        os.close(tmp_fd)
        shutil.copy2(wavelengthrange_file, tmp_path)
        wavelengthrange_file = tmp_path
        override_grating_wavelength_range = True          # the temp file is removed at the end
        import asdf
        af = asdf.open(wavelengthrange_file, mode='rw')
        idx = af['waverange_selector'].index(filter_grating)
        af.tree['wavelengthrange'][idx] = mask_wavelength_range(
            grating, filt, override_wavelength_range, tuple(float(v) for v in af.tree['wavelengthrange'][idx]))
        log(f"Setting {filter_grating} wavelength range to: {af.tree['wavelengthrange'][idx]}")

        af.update()
        af.close()
        with asdf.open(wavelengthrange_file, 'r') as af:
            idx = af['waverange_selector'].index(filter_grating)
            log(f"Verified modified range for {filter_grating}: {af.tree['wavelengthrange'][idx]}")

        step = AssignWcsStep()
        step.input_dir = input_dir
        step.override_wavelengthrange = wavelengthrange_file
    else:
        step = AssignWcsStep()
        step.input_dir = input_dir

    try:
        processed_model = step.run(input_model)
        has_science = True
    except NoDataOnDetectorError:
        # No open shutter projects onto this detector (typically NRS2, #681):
        # there are no source traces to mask. The failed-open shutters below
        # build their own WCS from the reference files, so they are still
        # masked. Work on a copy: slitlets_wcs writes wcsinfo onto its input.
        log(f"No open slits fall on {input_model.meta.instrument.detector}; "
            "masking failed-open shutters only")
        processed_model = input_model.copy()
        has_science = False


    msaoper_reffile = MSAFlagOpenStep().get_reference_file(processed_model, "msaoper")
    failed_slits = create_slitlets(msaoper_reffile)

    if has_science:
        source_slits = processed_model.meta.wcs.get_transform("gwa", "slit_frame").slits
    else:
        source_slits = []
    # slits = slits + failed_slits

    if has_science:
        wcs_reffile_names = create_reference_filename_dictionary(processed_model)
    else:
        # create_reference_filename_dictionary reads the names assign_wcs
        # recorded in meta.ref_file, which are absent when it raised: resolve
        # them from CRDS the way the step itself does (a fresh step, so the
        # failed-open shutters use the default wavelength range as above).
        ref_step = AssignWcsStep()
        wcs_reffile_names = {
            reftype: ref_step.get_reference_file(processed_model, reftype) or ""
            for reftype in ref_step.reference_file_types
        }

    # The fixed slits are always open, so their traces land on every exposure
    # whether or not the MSA configuration names them. Mask each one's own
    # footprint through the same WCS path (and the same wavelength-range
    # override) as the MSA slitlets, instead of blanking the whole band of rows
    # they sit in: most of that band is ordinary background, and the row and
    # per-quarter fits need it. A fixed slit the exposure's WCS already carries
    # (a fixed-slit source in the MSA metafile, or an NRS_FIXEDSLIT exposure)
    # is masked from there.
    in_wcs = {slit.name for slit in source_slits}
    fixed_slits = [slit for slit in _open_fixed_slits(processed_model)
                   if slit.name not in in_wcs]

    temp_mask = np.zeros(input_model.data.shape,dtype=int)
    fixed_mask = np.zeros(input_model.data.shape[-2:], dtype=bool)

    from jwst.datamodels import ImageModel
    for slits in [source_slits, failed_slits, fixed_slits]:
        if not slits:
            continue
        pipeline = slitlets_wcs(processed_model, wcs_reffile_names, slits)
        wcs = WCS(pipeline)

        meta_model = ImageModel()
        meta_model.meta.wcs = wcs
        meta_model.meta.wcsinfo = processed_model.meta.wcsinfo
        meta_model.meta.exposure.type = 'NRS_MSASPEC'
        meta_model.meta.wcs.bounding_box = generate_compound_bbox(meta_model, slits)

        for slitlet in slits:
            # The compound bounding box and the WCS are keyed on slit_id, which
            # is the name for an MSA slitlet and a number for a fixed slit.
            selector = _slit_selector(slitlet)
            bbox = meta_model.meta.wcs.bounding_box[selector]
            xmin, xmax, ymin, ymax = boundingbox_to_indices(processed_model.data.shape, bbox)
            if xmax <= xmin or ymax <= ymin:
                continue  # the slit does not project onto this detector
            y_indices, x_indices = np.mgrid[ymin:ymax, xmin:xmax]
            ra, dec, lam, _ = meta_model.meta.wcs(x_indices, y_indices, selector)
            subarray = wcs_to_dq((ra,dec,lam), 1)
            if slitlet.name in FIXED_SLIT_NAMES:
                fixed_mask[ymin:ymax, xmin:xmax] |= subarray > 0
            else:
                temp_mask[..., ymin:ymax, xmin:xmax] += subarray

    mask[temp_mask>0] = False
    if fixed_mask.any():
        # A fixed slit is far wider than a shutter and its light spills a few
        # pixels past the footprint in the cross-dispersion direction.
        from scipy.ndimage import binary_dilation
        mask[..., binary_dilation(fixed_mask, iterations=FIXED_SLIT_MASK_GROW_PX)] = False

    # Clean up per-process temp file if one was created
    if override_grating_wavelength_range:
        os.remove(wavelengthrange_file)

    return mask

        # if pictureframe_dir:
        #     log(f'Subtracting "picture frame" template files')
        #     if detector == 'nrs1':
        #         pictureframe_file = os.path.join(pictureframe_dir,'jwst_nirspec_pictureframe_0002.fits')
        #     else:
        #         pictureframe_file = os.path.join(pictureframe_dir,'jwst_nirspec_pictureframe_0001.fits')

        #     pictureframe_template = fits.getdata(pictureframe_file)

        #     # rescale the picture frame template so that its ~close to the data median
        #     pictureframe_template *= np.nanmedian(model.data[mask])

        #     coeffs = np.linspace(0.5, 1.5, 100)
        #     var = np.zeros_like(coeffs)
        #     for i,c in enumerate(coeffs):
        #         sub = model.data - c*pictureframe_template
        #         sub[~mask] = np.nan
        #         sigma_mad = median_absolute_deviation(sub, ignore_nan=True)
        #         var[i] = sigma_mad**2

        #     pictureframe_model = pictureframe_template * coeffs[np.argmin(var)]
        #     bkg_total += pictureframe_model

        # # Subtract pedestal in 4 horizontal quarters
        # if subtract_pedestal_quarters:
        #     log(f'Subtracting pedestal in 4 horizontal detector quarters')

        #     pedestal_model = np.zeros_like(model.data)

        #     # Define the 4 horizontal quarters (512 rows each)
        #     n_quarters = 4
        #     quarter_height = 2048 // n_quarters  # 512 rows

        #     for i in range(n_quarters):
        #         # Define the row range for this quarter
        #         row_start = i * quarter_height
        #         row_end = (i + 1) * quarter_height

        #         # Extract this quarter's data and mask
        #         quarter_data = (model.data - bkg_total)[row_start:row_end, :]
        #         quarter_mask = mask[row_start:row_end, :]

        #         # Calculate pedestal (median of valid pixels in this quarter)
        #         if sigma_clip:
        #             from astropy.stats import sigma_clipped_stats
        #             pedestal = sigma_clipped_stats(quarter_data[quarter_mask], sigma=3.0, maxiters=5)[1]
        #         else:
        #             pedestal = np.nanmedian(quarter_data[quarter_mask])

        #         log(f'  Quarter {i+1} (rows {row_start}:{row_end}): pedestal = {pedestal:.4f}')

        #         # Store pedestal in model
        #         pedestal_model[row_start:row_end, :] = pedestal

        #     # Add pedestal to total background
        #     bkg_total += pedestal_model


def _prefetch_detector1_references(uncal_files, mask_science_regions=False):
    """Pre-cache CRDS reference files for Detector1Pipeline to avoid race conditions.

    Multiple workers downloading the same CRDS file simultaneously can cause
    one to read a partially-written file. Running CRDS lookups on one file per
    unique detector beforehand ensures everything is cached.
    """
    import crds

    reftypes = [
        'dark', 'gain', 'ipc', 'linearity', 'mask',
        'readnoise', 'refpix', 'saturation', 'superbias',
    ]
    if mask_science_regions:
        reftypes += [
            'camera', 'collimator', 'disperser', 'fore', 'fpa',
            'msa', 'ote', 'wavelengthrange', 'msaoper', 'flat',
        ]

    seen_detectors = set()
    for uncal_file in uncal_files:
        hdr = fits.getheader(uncal_file)
        det = hdr.get('DETECTOR', 'NRS1')

        if det in seen_detectors:
            continue
        seen_detectors.add(det)

        log(f"Pre-fetching Detector1Pipeline CRDS references for {det} "
            f"using {os.path.basename(uncal_file)}")

        params = {
            "INSTRUME": "NIRSPEC",
            "DETECTOR": det,
            "EXP_TYPE": hdr.get('EXP_TYPE', 'NRS_MSASPEC'),
            "READPATT": hdr.get('READPATT', 'NRSIRS2'),
            "SUBARRAY": hdr.get('SUBARRAY', 'FULL'),
            "SUBSTRT1": hdr.get('SUBSTRT1', 1),
            "SUBSTRT2": hdr.get('SUBSTRT2', 1),
            "SUBSIZE1": hdr.get('SUBSIZE1', 2048),
            "SUBSIZE2": hdr.get('SUBSIZE2', 2048),
            "DATE-OBS": hdr.get('DATE-OBS', '2023-01-01'),
            "TIME-OBS": hdr.get('TIME-OBS', '00:00:00'),
        }
        if mask_science_regions:
            params.update({
                "FILTER": hdr.get('FILTER', 'CLEAR'),
                "GRATING": hdr.get('GRATING', 'G140M'),
            })

        try:
            refs = crds.getreferences(params, reftypes=reftypes, observatory='jwst')
            cached = [k for k, v in refs.items()
                      if v and 'N/A' not in v.upper() and 'NOT FOUND' not in v.upper()]
            log(f"  Cached {len(cached)}/{len(reftypes)} references: "
                f"{', '.join(sorted(cached))}")
        except Exception as e:
            log(f"  CRDS prefetch warning for {det}: {e}")

    log("Detector1Pipeline CRDS reference pre-fetch complete")


def _prefetch_crds_references(rate_files):
    """Pre-cache CRDS reference files to avoid multiprocessing race conditions.

    Multiple workers downloading the same CRDS file simultaneously can cause
    one to read a partially-written file (e.g. empty JSON). Running CRDS
    lookups on one file per detector beforehand ensures everything is cached.
    """
    from jwst.datamodels import ImageModel
    from jwst.assign_wcs import AssignWcsStep
    from jwst.assign_wcs.util import NoDataOnDetectorError
    from jwst.msaflagopen.msaflagopen_step import MSAFlagOpenStep

    seen_detectors = set()
    for rate_file in rate_files:
        det = 'nrs1' if 'nrs1' in os.path.basename(rate_file) else 'nrs2'
        if det in seen_detectors:
            continue
        seen_detectors.add(det)

        log(f"Pre-fetching CRDS references for {det} using {os.path.basename(rate_file)}")

        with ImageModel(rate_file) as model:
            # Run AssignWcsStep to trigger download of all WCS reference files
            step = AssignWcsStep()
            step.input_dir = os.path.dirname(rate_file)
            try:
                processed = step.run(model)
            except NoDataOnDetectorError:
                # No open shutter projects onto this detector (#681). The step
                # resolves its reference files before it builds the WCS, so
                # they are cached already; msaoper keys on the header alone.
                log(f"  No open slits fall on {det} in {os.path.basename(rate_file)}; "
                    "WCS references are cached, continuing")
                processed = model

            # Trigger msaoper reference download
            MSAFlagOpenStep().get_reference_file(processed, "msaoper")

        # Trigger pictureframe reference download
        _get_pictureframe_file(rate_file)

    log("CRDS reference pre-fetch complete")


def _get_pictureframe_file(rate_file):
    """Look up the NIRSpec pictureframe reference file via CRDS.

    The file is automatically downloaded to $CRDS_PATH on first use.
    Returns None if CRDS cannot resolve the reference.
    """
    import crds
    from jwst.datamodels import ImageModel

    with ImageModel(rate_file) as model:
        params = {
            "INSTRUME": "NIRSPEC",
            "DETECTOR": model.meta.instrument.detector,
            "EXP_TYPE": model.meta.exposure.type,
            "DATE-OBS": model.meta.observation.date,
            "TIME-OBS": model.meta.observation.time,
        }
    try:
        result = crds.getreferences(params, reftypes=['pictureframe'], observatory='jwst')
        pf = result.get('pictureframe', '')
        if not pf or pf.upper().startswith('N/A') or 'NOT FOUND' in pf.upper():
            log(f"CRDS has no pictureframe reference for this observation (returned: {pf!r})")
            return None
        if not os.path.isfile(pf):
            log(f"CRDS pictureframe file not found on disk: {pf} — check CRDS_PATH and network access")
            return None
        log(f"Using pictureframe reference: {pf}")
        return pf
    except Exception as e:
        log(f"CRDS pictureframe lookup failed: {e}")
    return None


def _fit_col_template(residual, mask, template, sigma_clip=True,
                      min_valid=20, n_clip_iter=5):
    """Per-column fit of residual[:,j] = alpha_j * template[:,j] + beta_j.

    Alternative to the flat per-column median used in the default col_1f step.
    Captures column-wise mismatches in the picture-frame template that the
    coarser per-quarter PF fit cannot correct. Returns an ndarray same shape
    as `residual`, with 0 in columns that have fewer than `min_valid` unmasked
    pixels.
    """
    from astropy.stats import median_absolute_deviation

    col_model = np.zeros_like(residual)
    _, n_cols = residual.shape

    for j in range(n_cols):
        col_mask = mask[:, j]
        if col_mask.sum() < min_valid:
            continue
        d = residual[col_mask, j]
        t = template[col_mask, j]

        # Degenerate: if the template column is essentially flat, only a
        # constant shift is identifiable — fall back to the column median.
        if np.ptp(t) == 0:
            col_model[:, j] = np.median(d)
            continue

        A = np.column_stack([t, np.ones_like(t)])
        (alpha, beta), _, _, _ = np.linalg.lstsq(A, d, rcond=None)

        if sigma_clip:
            for _ in range(n_clip_iter):
                resid = d - (alpha * t + beta)
                sigma_mad = median_absolute_deviation(resid)
                if sigma_mad == 0:
                    break
                keep = np.abs(resid - np.median(resid)) < 3.0 * sigma_mad
                if keep.sum() == len(d) or keep.sum() < min_valid:
                    break
                d, t = d[keep], t[keep]
                A = np.column_stack([t, np.ones_like(t)])
                (alpha, beta), _, _, _ = np.linalg.lstsq(A, d, rcond=None)

        col_model[:, j] = alpha * template[:, j] + beta

    return col_model


def subtract_background_from_rate_file(
        rate_file: str,
        override_wavelength_range: dict = {},
        n_iter: int = 5,
        subtract_2d: bool = False,
        box_size: int = 64,
        sigma_clip: bool = True,
        bkg_estimator: str = 'median',
        do_col_1f: str = True,
        do_row_1f: str = True,
        col_1f_method: str = 'template',
        plot: bool = True,
        save_backup: bool = False,
    ):

    from jwst.datamodels import ImageModel
    from astropy.stats import median_absolute_deviation

    input_dir = os.path.dirname(rate_file)

    # Self-skip if bkgsub has already run on this rate file. Single source of truth
    # is the CFBKGSUB primary-header bool — written by this function, cleared by
    # masks.restore_pre_bkgsub when undoing for a re-apply.
    with fits.open(rate_file) as _hdul:
        if bool(_hdul[0].header.get('CFBKGSUB', False)):
            log(f'Background subtraction already done for {os.path.basename(rate_file)}, skipping...')
            return

    # Drop any pre-existing CFBKG/CFBKGMASK *before* the ImageModel save below.
    # ImageModel.save() snapshots asdf refs to whatever extensions are present,
    # so deleting after save would leave dangling refs. In the normal flow these
    # extensions aren't present here (restore_pre_bkgsub clears them); this
    # protects against any inconsistent state surviving into a re-run.
    # A leftover VAR_POISSON_JWST (nirspec/variance.py) is put back as VAR_POISSON first, so
    # the subtraction starts from jwst's variance.
    with fits.open(rate_file, mode='update') as _hdul:
        if 'VAR_POISSON_JWST' in _hdul:
            _hdul['VAR_POISSON'].data[...] = _hdul['VAR_POISSON_JWST'].data
        for name in ('CFBKG', 'CFBKGMASK', 'VAR_POISSON_JWST'):
            try:
                del _hdul[name]
            except KeyError:
                pass

    with ImageModel(rate_file) as model:

        if not 'PRISM' in model.meta.instrument.grating:
            do_row_1f = False

        log(f'Subtracting background and rescaling variance for {os.path.basename(rate_file)}')

        # True indicates valid pixels
        slitmask = np.full(model.data.shape, True)

        # mask_slits covers the MSA slitlets, the failed-open shutters and the
        # fixed slits' own traces
        slitmask = mask_slits(model, input_dir, slitmask, override_wavelength_range=override_wavelength_range)

        slitmask[model.dq > 0] = False

        detector = 'nrs2'
        if 'nrs1' in rate_file:
            detector = 'nrs1'

        # Initialize background model
        bkg_total = np.zeros_like(model.data)

        # Track components for plotting
        pictureframe_model = None
        pedestal_model = None
        bkg2d_model = None
        col_model = None
        row_model = None

        # Look up pictureframe reference via CRDS
        pictureframe_file = _get_pictureframe_file(rate_file)
        use_pictureframe = pictureframe_file is not None

        if use_pictureframe:
            pictureframe_model_total = np.zeros_like(model.data)
            pictureframe_template = fits.getdata(pictureframe_file)
        if subtract_2d:
            bkg2d_model_total = np.zeros_like(model.data)
        if do_col_1f:
            col_model_total = np.zeros_like(model.data)
        if do_row_1f:
            row_model_total = np.zeros_like(model.data)


        from jwst.clean_flicker_noise.clean_flicker_noise import clip_to_background
        n_sigma, fit_histogram = 2.0, False

        for j in range(n_iter):
            log(f'Iteration {j+1}/{n_iter}')

            mask = slitmask.copy()
            clip_to_background(model.data-bkg_total, mask, sigma_upper=n_sigma, fit_histogram=fit_histogram, verbose=True)

            if use_pictureframe:
                log(f'Subtracting "picture frame" template (per-quarter fitting)')
                n_quarters = 4
                quarter_height = 2048 // n_quarters

                pictureframe_model = np.zeros_like(model.data)

                for i in range(n_quarters):
                    row_start = i * quarter_height
                    row_end = (i + 1) * quarter_height

                    q_data = model.data[row_start:row_end, :] - bkg_total[row_start:row_end, :]
                    q_mask = mask[row_start:row_end, :]
                    q_template = pictureframe_template[row_start:row_end, :]

                    # 2-parameter fit: data = coeff * template + pedestal
                    q_valid = q_data[q_mask]
                    q_templ_valid = q_template[q_mask]
                    A = np.column_stack([q_templ_valid, np.ones_like(q_templ_valid)])
                    (best_coeff, pedestal), _, _, _ = np.linalg.lstsq(A, q_valid, rcond=None)

                    # Iterative sigma clipping on the residuals
                    if sigma_clip:
                        for iteration in range(5):
                            residual = q_valid - (best_coeff * q_templ_valid + pedestal)
                            sigma_mad = median_absolute_deviation(residual)
                            clip_mask = np.abs(residual - np.median(residual)) < 3.0 * sigma_mad
                            if clip_mask.sum() == len(q_valid):
                                break  # converged, nothing more to clip
                            q_valid = q_valid[clip_mask]
                            q_templ_valid = q_templ_valid[clip_mask]
                            A = np.column_stack([q_templ_valid, np.ones_like(q_templ_valid)])
                            (best_coeff, pedestal), _, _, _ = np.linalg.lstsq(A, q_valid, rcond=None)

                    log(f'  Quarter {i+1} (rows {row_start}:{row_end}): '
                        f'PF coeff = {best_coeff:.4f}, pedestal = {pedestal:.4f}')

                    pictureframe_model[row_start:row_end, :] = best_coeff * q_template + pedestal

                pictureframe_model_total += pictureframe_model
                bkg_total += pictureframe_model

                # Re-clip mask against updated residual so subsequent steps
                # (2D background, 1/f) use a mask consistent with the post-PF data
                mask = slitmask.copy()
                clip_to_background(model.data-bkg_total, mask, sigma_upper=n_sigma, fit_histogram=fit_histogram, verbose=False)

            # if pictureframe_dir:
            #     log(f'Subtracting "picture frame" template (global coeff + per-quarter pedestal)')
            #     n_quarters = 4
            #     quarter_height = 2048 // n_quarters

            #     pictureframe_model = np.zeros_like(model.data)

            #     residual = (model.data - bkg_total)

            #     # Step 1: Fit a single global coefficient for the template
            #     global_valid = residual[mask]
            #     global_templ_valid = pictureframe_template[mask]

            #     A = global_templ_valid[:, np.newaxis]  # single-parameter fit (no constant)
            #     (best_coeff,), _, _, _ = np.linalg.lstsq(A, global_valid, rcond=None)

            #     if sigma_clip:
            #         for iteration in range(5):
            #             resid = global_valid - best_coeff * global_templ_valid
            #             sigma_mad = median_absolute_deviation(resid)
            #             clip_mask = np.abs(resid - np.median(resid)) < 3.0 * sigma_mad
            #             if clip_mask.sum() == len(global_valid):
            #                 break
            #             global_valid = global_valid[clip_mask]
            #             global_templ_valid = global_templ_valid[clip_mask]
            #             A = global_templ_valid[:, np.newaxis]
            #             (best_coeff,), _, _, _ = np.linalg.lstsq(A, global_valid, rcond=None)

            #     log(f'  Global PF coeff = {best_coeff:.4f}')
            #     pictureframe_model = best_coeff * pictureframe_template

            #     # Step 2: Fit per-quarter pedestals on the PF-subtracted residual
            #     pedestal_model = np.zeros_like(model.data)
            #     pf_residual = residual - pictureframe_model

            #     for i in range(n_quarters):
            #         row_start = i * quarter_height
            #         row_end = (i + 1) * quarter_height

            #         q_resid = pf_residual[row_start:row_end, :]
            #         q_mask = mask[row_start:row_end, :]

            #         if sigma_clip:
            #             from astropy.stats import sigma_clipped_stats
            #             pedestal = sigma_clipped_stats(q_resid[q_mask], sigma=3.0, maxiters=5)[1]
            #         else:
            #             pedestal = np.nanmedian(q_resid[q_mask])

            #         log(f'  Quarter {i+1} (rows {row_start}:{row_end}): pedestal = {pedestal:.4f}')
            #         pedestal_model[row_start:row_end, :] = pedestal

            #     pictureframe_model_total += pictureframe_model
            #     pedestal_model_total += pedestal_model
            #     bkg_total += pictureframe_model + pedestal_model

            if subtract_2d:
                from photutils.background import Background2D, MedianBackground
                from astropy.stats import SigmaClip
                match bkg_estimator:
                    case 'median':
                        bkg_est = MedianBackground()
                    case _:
                        bkg_est = None
                if sigma_clip:
                    sclip = SigmaClip(sigma=3.0, maxiters=5)
                else:
                    sclip = None

                bkg = Background2D(
                    model.data - bkg_total,
                    box_size=box_size,
                    filter_size=(3,3),
                    mask=~mask,
                    sigma_clip=sclip,
                    bkg_estimator=bkg_est,
                )

                bkg2d_model = bkg.background
                bkg_total += bkg2d_model
                bkg2d_model_total += bkg2d_model


            if do_col_1f:
                if col_1f_method == 'template' and use_pictureframe:
                    log(f'Subtracting column 1/f via per-column PF template fit')
                    col_model = _fit_col_template(
                        model.data - bkg_total, mask, pictureframe_template,
                        sigma_clip=sigma_clip,
                    )
                else:
                    if col_1f_method == 'template' and not use_pictureframe:
                        log(f'WARNING: col_1f_method="template" requested but no PF template '
                            f'available; falling back to per-column median')
                    rate_masked = (model.data - bkg_total).copy()
                    rate_masked[~mask] = np.nan

                    with warnings.catch_warnings():
                        warnings.simplefilter('ignore')
                        col_model = np.nanmedian(rate_masked, axis=0)[np.newaxis,:]
                    col_model[~np.isfinite(col_model)] = 0.0

                bkg_total += col_model
                col_model_total += col_model

            if do_row_1f:
                rate_masked = (model.data - bkg_total).copy()
                rate_masked[~mask] = np.nan

                with warnings.catch_warnings():
                    warnings.simplefilter('ignore')
                    full_row_masked = np.sum(np.isfinite(rate_masked),axis=1)==0
                    rate_masked[full_row_masked,:] = np.nanmedian(rate_masked)
                    row_model = np.nanmedian(rate_masked, axis=1)[:,np.newaxis]
                row_model[~np.isfinite(row_model)] = 0.0

                bkg_total += row_model
                row_model_total += row_model


        # Point the names the plotting code expects at the totals
        if use_pictureframe:
            pictureframe_model = pictureframe_model_total
            # pedestal_model = pedestal_model_total
        if subtract_2d:
            bkg2d_model = bkg2d_model_total
        if do_col_1f:
            col_model = col_model_total
        if do_row_1f:
            row_model = row_model_total

        if plot:
            from campfire_pipeline.nirspec.plots import plot_bkg_subtraction
            plot_bkg_subtraction(
                rate_file, model.data, mask,
                pictureframe_model=pictureframe_model,
                pedestal_model=pedestal_model,
                bkg2d_model=bkg2d_model,
                col_model=col_model,
                row_model=row_model,
            )

        rate_new = model.data - bkg_total

        model.data = rate_new

        # VAR_RNOISE is rescaled below, with the Poisson variance (nirspec/variance.py)
        var_rescale = 1.0

        log(f"Saving to {os.path.basename(rate_file)}")
        time = datetime.now()
        stepdescription = f"Subtracted pedestal, rescaled variance {time.strftime('%Y-%m-%d %H:%M:%S')}"
        model.add_history_entry(stepdescription)

        if save_backup:
            shutil.copy2(rate_file, rate_file.replace('_rate.fits', '_rate_before_bkgsub.fits'))

        model.save(rate_file)

    # Bundle the bkg image, bkg-fit mask, variance-rescale factor, and timestamp
    # into the rate file itself so the bkgsub state can't desync from the rate.
    # CFBKGSUB is the single source of truth for "bkgsub has run on this file".
    # CFBKG/CFBKGMASK were dropped above the ImageModel block so we just append.
    with fits.open(rate_file, mode='update') as hdul:
        hdr = hdul[0].header
        hdr['CFBKGSUB'] = (True, 'Background subtraction applied to SCI')
        hdr['CFBKGRMS'] = (var_rescale, 'VAR_RNOISE rescale factor from bkg sub')
        hdr['CFBKGDT'] = (time.strftime('%Y-%m-%dT%H:%M:%S'), 'Timestamp of last bkg sub')
        hdul.append(fits.ImageHDU(bkg_total.astype(np.float32), name='CFBKG'))
        hdul.append(fits.ImageHDU(mask.astype(np.uint8), name='CFBKGMASK'))

    # The read-noise rescale fitted on the background pixels with the Poisson variance included,
    # the Poisson variance from each pixel's row neighbors, and ERR = sqrt(VP + VR)
    # (nirspec/variance.py); jwst's Poisson array is kept as VAR_POISSON_JWST.
    from campfire_pipeline.nirspec import variance as V
    frac = V.apply_to_rate(rate_file)
    log(f'VAR_RNOISE scaled by {fits.getval(rate_file, "CFBKGRMS"):.3f}; Poisson variance from row neighbors '
        f'({V.VERSION}), {100 * frac:.3f} % of lit pixels keep their own')


def _write_flicker_mask(uncal_file, workspace_dir, override_wavelength_range=None):
    """Write CAMPFIRE's trace mask as a ``user_mask`` for clean_flicker_noise.

    The mask must exist before Detector1Pipeline runs, so it is built from the
    uncal's metadata alone: ``mask_slits`` only needs the instrument setup and
    the MSA metafile to place the traces. Nonzero marks background pixels.
    Returns the path of the mask file, written next to the uncal.
    """
    from jwst import datamodels
    from jwst.datamodels import ImageModel

    with datamodels.open(uncal_file) as uncal:
        shape = (uncal.meta.subarray.ysize, uncal.meta.subarray.xsize)
        model = ImageModel(data=np.zeros(shape, dtype=np.float32))
        model.update(uncal)

    mask = mask_slits(
        model, workspace_dir, np.full(shape, True),
        override_wavelength_range=override_wavelength_range or {})
    model.close()

    mask_file = os.path.join(
        workspace_dir,
        os.path.basename(uncal_file).replace('_uncal.fits', '_flickermask.fits'))
    out = ImageModel(data=mask.astype(np.float32))
    out.save(mask_file)
    out.close()
    return mask_file


def _flicker_step_status(rate_file):
    """clean_flicker_noise's recorded status in *rate_file* (None if unreadable)."""
    try:
        return fits.getheader(rate_file).get('S_CLNFNS')
    except Exception:
        return None


def run_stage1_single_uncal(
        uncal_file,
        workspace_dir,
        do_clean_flicker_noise=True,
        mask_science_regions=True,
        cleanup_uncal=True,
        cleanup_rateints=True,
        override_wavelength_range=None,
        flicker_fit_method='median',
        flicker_background_method='median',
        flicker_n_sigma=1.5,
    ):
    """
    Runs the JWST Detector1Pipeline on a single *_uncal.fits file.
    Optionally includes the clean_flicker_noise step, masked with CAMPFIRE's
    trace mask (*override_wavelength_range* as in the rate-level pass). The
    stock picture_frame step is always skipped.
    """

    # Handle directory changes
    prev_cwd = os.getcwd()

    os.chdir(workspace_dir)

    try:
        from jwst.pipeline import Detector1Pipeline
        from jwst.assign_wcs.util import NoDataOnDetectorError

        rate_file = uncal_file.replace('_uncal.fits', '_rate.fits')

        # The in-ramp 1/f fit must not see source light. Hand the step
        # CAMPFIRE's own trace mask (the one the rate-level pass uses: full
        # traces over the extended wavelength range, failed-open shutters,
        # the fixed slits) rather than let it build its nominal-range one.
        # If that mask cannot be built, fall back to the step's own.
        user_mask = None
        if do_clean_flicker_noise and mask_science_regions:
            try:
                user_mask = _write_flicker_mask(
                    uncal_file, workspace_dir, override_wavelength_range)
            except Exception as e:
                log(f"Could not build the trace mask for {uncal_file} ({e}); "
                    "clean_flicker_noise will mask science regions itself")

        def _call(mask_science_regions, user_mask=None):
            flicker = {
                'skip': not do_clean_flicker_noise,
                # Set explicitly: CRDS supplies its own values for these
                # (pars-cleanflickernoisestep) and would otherwise decide them.
                'fit_method': flicker_fit_method,
                'background_method': flicker_background_method,
                'n_sigma': flicker_n_sigma,
                'mask_science_regions': mask_science_regions and user_mask is None,
                'save_mask': False,
            }
            if user_mask is not None:
                flicker['user_mask'] = user_mask
            steps = {
                    'clean_flicker_noise': flicker,
                    'jump': {
                        'skip': False, # testing, should be False normally
                        'expand_large_events': True, # testing, should be True normally
                    }
                }
            if 'picture_frame' in Detector1Pipeline.step_defs:
                # jwst >= 2.0. The picture frame is removed by the rate-level
                # pass (subtract_background_from_rate_file), never in-ramp.
                steps['picture_frame'] = {'skip': True}
            Detector1Pipeline.call(uncal_file,
                save_results=True,
                steps=steps,
            )

        try:
            _call(mask_science_regions, user_mask)
            # jwst >= 3.0 no longer raises when the step cannot assign a WCS
            # for its own science mask: it marks itself FAILED and returns the
            # ramp uncorrected.
            flicker_failed = (do_clean_flicker_noise
                              and _flicker_step_status(rate_file) == 'FAILED')
        except NoDataOnDetectorError:
            # jwst < 3.0: clean_flicker_noise runs assign_wcs to find the
            # science regions, which raises when no open shutter projects onto
            # this detector (typically NRS2, #681).
            if not (do_clean_flicker_noise and mask_science_regions):
                raise
            flicker_failed = True
        if flicker_failed:
            # There are no source traces to mask (failed-open shutters are left
            # to the step's sigma clip); without the rerun the exposure gets no
            # in-ramp 1/f correction (or, before jwst 3.0, no rate file at all).
            log(f"clean_flicker_noise could not mask science regions for {uncal_file}; "
                "re-running Detector1Pipeline with mask_science_regions=False")
            _call(False)
        if user_mask is not None and os.path.exists(user_mask):
            os.remove(user_mask)
        if cleanup_uncal:
            log(f'Finished Detector1Pipeline for {uncal_file}, removing...')
            os.remove(uncal_file)
        if cleanup_rateints:
            os.remove(uncal_file.replace('_uncal.fits', '_rateints.fits'))

        return 1

    except Exception as e:
        log(f"ERROR: Detector1Pipeline FAILED for {uncal_file}: {e}")
        import traceback
        log(traceback.format_exc())
        return 0

    finally:
        # Always restore working directory
        os.chdir(prev_cwd)
