"""IFU stage 3: calibrated frames to one background-subtracted cube per
disperser.

For each grating/filter of the observation, with both detectors and all
dithers as input:

1. A first cube from the frames as they are.
2. Outlier rejection against it (``outlier.py``), without the bright-source
   guard; a second cube from the cleaned frames.
3. Outlier rejection again, from the unflagged frames against the second
   cube, with the guard. These flags are final: they are written to each
   frame's ``CFOUTLR`` extension (the frame's SCI is left as it was) and
   applied in memory for the final cube.
4. The final cube (``cube_build``, drizzle weighting, one band).
   The gratings' cubes have a linear wavelength axis, with a step about
   one detector pixel wide (``cube_build``'s default). The prism's has
   ``cube_build``'s non-linear one (``linear_wave=False``): the prism's
   dispersion changes several-fold over its range, and the linear
   default, 0.005 micron, the width of its bluest pixels, oversamples
   the rest up to 4.5 times. On GS-3073 (PID 1216) the non-linear cube
   has 367 channels for 941, about the MSA spectra's sampling; adjacent
   channels in the sky correlate at 0.27 for 0.54; aperture and line
   fluxes agree within 0.1%.
5. Background (``background.py``): sky spectrum and smooth 2D term from the
   spaxels off the source mask; then the error check.
6. One spectrum file per target (``extract.py``, ``spectrum.py``),
   ``<obs>_<grating>_<filter>_<id>_spec.fits``, carrying the cube. This
   runs on an existing cube too, so changing an aperture rebuilds no cube.

With fewer than ``min_dithers`` exposures per detector the comparison with
a cube is not made (a cube of one or two dithers predicts little), only the
noisy-pixel cut, and one cube is built.

The cube file (``<obs>_<grating>_<filter>_s3d.fits``) is the jwst cube
with SCI background-subtracted and, added: ``BKG`` (what was subtracted),
``SRCMASK`` (the source mask on the cube's spaxels, 1 = source, 255 =
outside the footprint) and ``ERRRATIO`` (per channel, sky scatter over
ERR, before any rescaling).
"""

import json
import os
import shutil
from datetime import datetime, timezone

import numpy as np
from astropy.io import fits
from astropy.wcs import WCS

from campfire_pipeline.common.io import log
from campfire_pipeline.nirspec.ifu import background, outlier
from campfire_pipeline.nirspec.ifu.geometry import cube_celestial


def group_by_disperser(cal_files):
    """``{(grating, filter): [cal files]}``, lower case."""
    groups = {}
    for f in sorted(cal_files):
        h = fits.getheader(f)
        groups.setdefault((h['GRATING'].lower(), h['FILTER'].lower()), []).append(f)
    return groups


def build_cube(cal_files, out_path, flags=None, scale=0.0, coord_system='skyalign',
               linear_wave=True):
    """Run ``cube_build`` on *cal_files*, with *flags* applied in memory."""
    from jwst.cube_build import CubeBuildStep
    from stdatamodels.jwst import datamodels
    from stdatamodels.jwst.datamodels import dqflags

    asn = dict(asn_type='spec3', asn_rule='DMS_Level3_Base', asn_id='a3001',
               program='noprogram', asn_pool='none',
               products=[dict(name=os.path.basename(out_path).replace('_s3d.fits', ''),
                              members=[dict(expname=f, exptype='science') for f in cal_files])])
    asn_path = out_path.replace('_s3d.fits', '_asn.json')
    with open(asn_path, 'w') as fh:
        json.dump(asn, fh, indent=1)
    bad = dqflags.pixel['DO_NOT_USE'] | dqflags.pixel['OUTLIER']
    container = datamodels.open(asn_path)
    try:
        if flags:
            for model, f in zip(container, cal_files):
                flag = flags[f]
                model.data[flag] = np.nan
                model.dq[flag] |= bad
        cubes = CubeBuildStep.call(container, save_results=False, weighting='drizzle',
                                   output_type='band', scalexy=scale,
                                   coord_system=coord_system, linear_wave=linear_wave)
        cube = cubes[0] if hasattr(cubes, '__getitem__') else cubes
        cube.save(out_path)
        cube.close()
    finally:
        container.close()
        os.remove(asn_path)
    return out_path


def write_flags(cal_file, flag):
    """Record the final outlier flags of a frame in its ``CFOUTLR`` extension."""
    with fits.open(cal_file, mode='update') as hdul:
        data = flag.astype(np.uint8)
        if 'CFOUTLR' in hdul:
            hdul['CFOUTLR'].data = data
        else:
            hdul.append(fits.ImageHDU(data, name='CFOUTLR'))
        hdul[0].header['CFOUTLR'] = (True, 'outlier flags in the CFOUTLR extension')
        hdul[0].header['CFOUTLRN'] = (int(flag.sum()), 'pixels flagged as outliers')


def mask_on_cube(mask_file, celestial, shape, threshold=0.25):
    """Fraction of each spaxel covered by the source mask, as a bool image."""
    with fits.open(mask_file) as hdul:
        mask = hdul['MASK'].data > 0
        mwcs = WCS(hdul['MASK'].header)
    yy, xx = np.mgrid[:mask.shape[0], :mask.shape[1]]
    ra, dec = mwcs.all_pix2world(xx, yy, 0)
    cx, cy = celestial.all_world2pix(ra, dec, 0)
    xi, yi = np.round(cx).astype(int), np.round(cy).astype(int)
    ok = (xi >= 0) & (xi < shape[1]) & (yi >= 0) & (yi < shape[0])
    total = np.zeros(shape)
    count = np.zeros(shape)
    np.add.at(total, (yi[ok], xi[ok]), mask[ok])
    np.add.at(count, (yi[ok], xi[ok]), 1)
    return total / np.maximum(count, 1) > threshold


def finish_cube(cube_path, mask_file, settings, provenance):
    """Subtract the background of the cube at *cube_path*, check its errors
    and add the CAMPFIRE extensions and header cards. Returns statistics."""
    with fits.open(cube_path) as hdul:
        hdul = fits.HDUList([h.copy() for h in hdul])
    sci = hdul['SCI'].data.astype(np.float32)
    err = hdul['ERR'].data.astype(np.float32)
    footprint = np.isfinite(sci).mean(axis=0) > settings['footprint_coverage']
    celestial = cube_celestial(hdul)
    source = mask_on_cube(mask_file, celestial, sci.shape[1:])
    sky = footprint & ~source
    stats = {'sky_spaxels': int(sky.sum()), 'footprint_spaxels': int(footprint.sum())}
    if sky.sum() < settings['min_sky_spaxels']:
        log(f"{os.path.basename(cube_path)}: only {sky.sum()} sky spaxels, no background subtracted")
        model = np.zeros(sci.shape, np.float32)
        ratio = np.full(sci.shape[0], np.nan, np.float32)
        order = -1
    else:
        spectrum = background.sky_spectrum(sci, sky)
        model = np.broadcast_to(np.nan_to_num(spectrum)[:, None, None], sci.shape).astype(np.float32)
        order = settings['background_order']
        model = model + background.polynomial_background(
            sci - model, sky, order=order, n_blocks=settings['background_blocks'])
        ratio = background.error_ratio(sci - model, err, sky).astype(np.float32)
    median_ratio = float(np.nanmedian(ratio)) if np.isfinite(ratio).any() else np.nan
    scale = 1.0
    if (settings['rescale_errors'] and np.isfinite(median_ratio)
            and abs(median_ratio - 1) > settings['error_tolerance']):
        scale = median_ratio
    hdul['SCI'].data = (sci - model).astype(np.float32)
    hdul['ERR'].data = (err * scale).astype(np.float32)
    header = hdul['SCI'].header.copy()
    srcmask = np.where(footprint, source, 255).astype(np.uint8)
    hdul.append(fits.ImageHDU(model, header=header, name='BKG'))
    hdul.append(fits.ImageHDU(srcmask, header=celestial.to_header(), name='SRCMASK'))
    hdul.append(fits.ImageHDU(ratio, name='ERRRATIO'))
    ph = hdul[0].header
    ph['CFBKGORD'] = (order, 'order of the 2D background polynomial (-1: none)')
    ph['CFBKGNSK'] = (int(sky.sum()), 'sky spaxels the background was measured on')
    ph['CFERRRAT'] = (median_ratio if np.isfinite(median_ratio) else -1.0,
                      'median sky scatter / ERR before rescaling')
    ph['CFERRSCL'] = (scale, 'factor ERR was multiplied by')
    for key, (value, comment) in provenance.items():
        ph[key] = (value, comment)
    tmp = cube_path + '.tmp'
    hdul.writeto(tmp, overwrite=True)
    os.replace(tmp, cube_path)
    stats.update(error_ratio=median_ratio, error_scale=scale)
    return stats


def _dithers_per_detector(cal_files):
    counts = {}
    for f in cal_files:
        d = fits.getval(f, 'DETECTOR')
        counts[d] = counts.get(d, 0) + 1
    return min(counts.values())


def stamp_slice_angle(cube_file, cal_file):
    """Record in the cube's primary header (``CFSLCPA``) the position angle
    of the slices' long axis, measured from the slice WCS of ``cal_file``.
    The portal's default pseudo-slit runs along it. A cube that has it is
    left alone."""
    if 'CFSLCPA' in fits.getheader(cube_file):
        return
    from stdatamodels.jwst import datamodels
    from campfire_pipeline.nirspec.ifu.geometry import detector_sky, slice_position_angle

    with datamodels.open(cal_file) as model:
        slicemap, ra, dec, _ = detector_sky(model)
    pa = slice_position_angle(slicemap, ra, dec)
    fits.setval(cube_file, 'CFSLCPA', value=round(pa, 3),
                comment='[deg] PA of the slices (long axis), E of N')


def run_stage3(obs, stage_config, n_processes=1, overwrite=False, stage2_config=None, root=None):
    """Orchestrate IFU stage 3 for one observation. Returns the cube paths."""
    import glob
    from campfire_pipeline.nirspec.ifu.spectrum import spectrum_path, write_target_spectrum
    from campfire_layout import campfire_root
    from campfire_pipeline.common.version import get_reduction_version
    from campfire_pipeline.nirspec.ifu.stage2 import register_frames

    log(f"IFU stage 3 config for {obs.name}: {stage_config}")
    expected = [f.replace('_rate.fits', '_cal.fits')
                for f in obs.select_files(obs.glob('_rate.fits'))]
    cal_files = [f for f in expected if os.path.exists(f)]
    missing = [os.path.basename(f) for f in expected if f not in cal_files]
    if missing:
        log(f"{len(missing)} of {len(expected)} rate files have no calibrated frame (no data "
            f"on the detector, or stage2 failed): {', '.join(missing)}")
    if not cal_files:
        raise RuntimeError(f"No calibrated frames for observation {obs.name}: run stage2 first")
    mask_file = os.path.join(obs.workspace_dir, f'{obs.name}_srcmask.fits')
    if stage2_config is None and (not os.path.exists(mask_file)
                                  or 'CFWCSDX' not in fits.getheader(mask_file)):
        raise RuntimeError(f"{mask_file} is missing or out of date: run stage2 first")
    # The frames must carry the mask's WCS correction before any cube is
    # built; stage 2 normally applied it already, and then this changes nothing.
    mask_file, _, _ = register_frames(
        obs, cal_files, (stage2_config or {}).get('source_mask'), root or campfire_root(),
        n_processes=n_processes)
    rej = stage_config['outlier']
    geometry = dict(scale=stage_config['scale'], coord_system=stage_config['coord_system'])
    tmp_dir = os.path.join(obs.workspace_dir, 'ifu_stage3_tmp')
    cubes = []
    for (grating, filt), files in group_by_disperser(cal_files).items():
        out = os.path.join(obs.workspace_dir, f'{obs.name}_{grating}_{filt}_s3d.fits')
        geometry['linear_wave'] = grating != 'prism'
        if os.path.exists(out) and not overwrite:
            log(f"{os.path.basename(out)} exists, skipped")
            stamp_slice_angle(out, files[0])
            cubes.append(out)
            continue
        n_dithers = _dithers_per_detector(files)
        compare = rej['enabled'] and n_dithers >= rej['min_dithers']
        log(f"{obs.name} {grating}/{filt}: {len(files)} frames, {n_dithers} dithers per "
            f"detector; outlier comparison {'on' if compare else 'off'}")
        os.makedirs(tmp_dir, exist_ok=True)
        try:
            if compare:
                first = build_cube(files, os.path.join(tmp_dir, 'pass0_s3d.fits'), **geometry)
                flags, stats = outlier.flag_group(files, first, rej, guard=0.0,
                                                  n_processes=n_processes)
                log(f"  pass 1: {stats['fraction']:.3%} of pixels flagged")
                second = build_cube(files, os.path.join(tmp_dir, 'pass1_s3d.fits'),
                                    flags=flags, **geometry)
                flags, stats = outlier.flag_group(files, second, rej, guard=rej['guard'],
                                                  n_processes=n_processes)
            elif rej['enabled']:
                flags, stats = outlier.flag_group(files, None, rej, guard=0.0,
                                                  n_processes=n_processes)
            else:
                flags, stats = None, {'fraction': 0.0, 'persistent': 0}
            log(f"  final: {stats['fraction']:.3%} of pixels flagged, "
                f"{stats['persistent']} persistent")
            if flags:
                for f in files:
                    write_flags(f, flags[f])
            build_cube(files, out, flags=flags, **geometry)
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)
        provenance = {
            'CMPFRVER': (get_reduction_version(), 'campfire-pipeline version (PEP 440)'),
            'CMPFRTIM': (datetime.now(timezone.utc).isoformat(timespec='seconds'),
                         'UTC time of reduction'),
            'CFNDITH': (n_dithers, 'exposures per detector'),
            'CFOUTCMP': (bool(compare), 'outliers rejected against a model cube'),
            'CFOUTFRC': (stats['fraction'], 'fraction of pixels flagged as outliers'),
            'CFOUTSNR': (rej['snr'], 'outlier threshold in sigma'),
            'CFOUTGRD': (rej['guard'], 'bright-source guard in sigma'),
            'CFWCSDX': (fits.getval(mask_file, 'CFWCSDX'), '[arcsec] correction to the IFU WCS, east'),
            'CFWCSDY': (fits.getval(mask_file, 'CFWCSDY'), '[arcsec] correction to the IFU WCS, north'),
            'CFMSKSRC': (fits.getval(mask_file, 'CFMSKSRC'), 'where the source mask comes from'),
        }
        result = finish_cube(out, mask_file, stage_config, provenance)
        stamp_slice_angle(out, files[0])
        log(f"  {os.path.basename(out)}: {result['sky_spaxels']} of "
            f"{result['footprint_spaxels']} spaxels are sky; scatter / ERR = "
            f"{result['error_ratio']:.2f}, ERR scaled by {result['error_scale']:.2f}")
        cubes.append(out)

    plot = stage_config.get('plot', True)
    if plot:
        from campfire_pipeline.nirspec.plots import plot_ifu_cube_qa, plot_ifu_spectrum_qa
    if not obs.targets:
        log(f"{obs.name} has no targets: no spectra extracted")
    for cube_file in cubes:
        if plot:
            plot_ifu_cube_qa(cube_file, cube_file.replace('_s3d.fits', '_cube.pdf'),
                             targets=obs.targets,
                             default_radius=stage_config['extract']['radius'])
        wanted = set()
        for target in obs.targets:
            path, spec = write_target_spectrum(cube_file, target, stage_config['extract'])
            wanted.add(path)
            if plot:
                plot_ifu_spectrum_qa(path, path.replace('_spec.fits', '_spec.pdf'))
            good = np.isfinite(spec['fnu'])
            log(f"  {os.path.basename(path)}: {good.sum()} of {good.size} channels, "
                f"median coverage {np.nanmedian(spec['coverage']):.2f}")
        for stale in sorted(set(glob.glob(spectrum_path(cube_file, 0).replace('_0_spec', '_*_spec')))
                            - wanted):
            log(f"  {os.path.basename(stale)} is for a target no longer in the observation; "
                "left in place")
    return cubes
