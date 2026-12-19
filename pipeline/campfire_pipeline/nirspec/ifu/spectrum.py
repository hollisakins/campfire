"""The final file of an IFU target: ``{obs}_{grating}_{filter}_{id}_spec.fits``.

An IFU spectrum file is the target's 1D spectrum and the cube it came from:
a feature in the spectrum is checked in the cube, so they travel together.
With several targets in one observation each file carries its own copy of
the cube.

It shares the MSA spectrum file's name, primary header and ``SPEC1D``
(columns and units), so zfit, linefit and the summary read either. The rest
is the cube, not a 2D slit spectrum. Readers tell the two apart by
``EXP_TYPE = 'NRS_IFU'`` in the primary header, or by ``SCI`` being 3D.

====  ===========  ==========================================================
 0    PRIMARY      the cube's primary header; the target (``CFTARGID``,
                   ``SRCRA``/``SRCDEC``) and its aperture (``CFAP*``)
 1    SPEC1D       wave (um), fnu, fnu_err (uJy), flam, flam_err
                   (erg/s/cm2/A), coverage (``extract.py``)
 2    SCI          the cube (nwave, ny, nx), MJy/sr, background-subtracted,
                   with its 3D WCS
 3    ERR          its error
 4    DQ
 5    WMAP         cube_build's weight map
 6    BKG          the background subtracted from SCI
 7    SRCMASK      the source mask on the spaxels (1 = source, 255 = outside
                   the footprint)
 8    APERTURE     the aperture's weights on the spaxels
 9    ERRRATIO     per channel, sky scatter over ERR before any rescaling
 10   EXPOSURES    one row per exposure and detector
 11   WCS-TABLE    the wavelength of each channel, which the prism's
                   SCI header refers to (``CTYPE3 = 'WAVE-TAB'``)
====  ===========  ==========================================================

``SPEC1D`` stays at index 1, where zfit and the client read it. Other HDUs
are found by name.
"""

import os

import numpy as np
from astropy.io import fits
from astropy.table import Table

from campfire_pipeline.nirspec.ifu import extract
from campfire_pipeline.nirspec.ifu.geometry import cube_celestial, cube_wave

CUBE_HDUS = ('SCI', 'ERR', 'DQ', 'WMAP', 'BKG', 'SRCMASK')


def spectrum_path(cube_file, target_id):
    """``<obs>_<grating>_<filter>_<id>_spec.fits`` beside ``..._s3d.fits``."""
    return cube_file.replace('_s3d.fits', f'_{int(target_id)}_spec.fits')


def exposures_table(hdrtab, ra, dec):
    """EXPOSURES rows, one per exposure and detector, in the MSA columns
    that apply to an IFU exposure."""
    n = len(hdrtab)
    col = lambda name, fill: (np.asarray(hdrtab[name]) if name in hdrtab.columns.names
                              else np.full(n, fill))
    return Table({
        'filename': [str(f).replace('_cal.fits', '') for f in col('FILENAME', '')],
        'detector': [str(d) for d in col('DETECTOR', '')],
        'dither_type': [str(p) for p in col('PATTTYPE', '')],
        'nod_type': np.full(n, 'IFU'),
        'dither_number': col('PATT_NUM', -1).astype(int),
        'exptime': col('EFFEXPTM', np.nan).astype(float),
        'source_ra': np.full(n, ra), 'source_dec': np.full(n, dec),
        'v3pa': col('PA_V3', np.nan).astype(float),
        'fixed_slit': np.zeros(n, bool), 'slit_name': np.full(n, 'IFU'),
    })


def exposure_time(hdrtab):
    """Seconds on source: each exposure once, though both detectors of a
    grating exposure are inputs to the cube (``cube_build`` adds them)."""
    names = [str(f) for f in hdrtab['FILENAME']]
    seen = {}
    for name, t in zip(names, hdrtab['EFFEXPTM']):
        seen[name.replace('_nrs1', '').replace('_nrs2', '')] = float(t)
    return sum(seen.values())


def write_target_spectrum(cube_file, target, settings, out_path=None):
    """Extract *target* from *cube_file* and write its spectrum file.

    *settings* is ``[nirspec.ifu.stage3.extract]``. Returns the path and
    the extracted spectrum (dict from ``extract.extract_spectrum``).
    """
    out_path = out_path or spectrum_path(cube_file, target['id'])
    with fits.open(cube_file) as cube:
        sci, err = cube['SCI'].data, cube['ERR'].data
        sh = cube['SCI'].header
        wcs = cube_celestial(cube)
        wave = cube_wave(cube)
        a, b, pa = extract.aperture(target, settings['radius'])
        weights = extract.aperture_weights(wcs, sci.shape[1:], target['ra'], target['dec'],
                                           a, b, pa, oversample=settings['oversample'])
        spaxel_sr = float(sh.get('PIXAR_SR') or
                          (abs(wcs.proj_plane_pixel_scales()[0].value) * np.pi / 180) ** 2)
        spec = extract.extract_spectrum(sci, err, wave, weights, spaxel_sr,
                                        min_coverage=settings['min_coverage'])
        primary = cube[0].header.copy()
        primary['FILENAME'] = (os.path.basename(out_path), 'Name of the file')
        primary['EFFEXPTM'] = (exposure_time(cube['HDRTAB'].data),
                               '[s] on source, each exposure counted once')
        primary['CFTARGID'] = (int(target['id']), 'target id in the observation')
        if target.get('name'):
            primary['CFTARGNM'] = (str(target['name']), 'target name')
        primary['SRCRA'] = (target['ra'], '[deg] target position (imaging frame)')
        primary['SRCDEC'] = (target['dec'], '[deg] target position (imaging frame)')
        primary['CFAPA'] = (a, '[arcsec] aperture semi-axis a')
        primary['CFAPB'] = (b, '[arcsec] aperture semi-axis b')
        primary['CFAPPA'] = (pa, '[deg] position angle of a, east of north')
        primary['CFAPCORR'] = (False, 'no aperture correction applied')
        primary['CFCUBE'] = (os.path.basename(cube_file), 'cube the spectrum was extracted from')

        t = Table(spec)
        for c, u in (('wave', 'um'), ('fnu', 'uJy'), ('fnu_err', 'uJy'),
                     ('flam', 'erg Angstrom-1 s-1 cm-2'), ('flam_err', 'erg Angstrom-1 s-1 cm-2')):
            t[c].unit = u
        spec1d = fits.BinTableHDU(t, name='SPEC1D')

        hdus = [fits.PrimaryHDU(header=primary), spec1d]
        for name in CUBE_HDUS:
            if name in cube:
                hdus.append(fits.ImageHDU(cube[name].data, header=cube[name].header, name=name))
        hdus.append(fits.ImageHDU(weights.astype(np.float32), header=wcs.to_header(), name='APERTURE'))
        if 'ERRRATIO' in cube:
            hdus.append(fits.ImageHDU(cube['ERRRATIO'].data, header=cube['ERRRATIO'].header,
                                      name='ERRRATIO'))
        hdus.append(fits.BinTableHDU(exposures_table(cube['HDRTAB'].data, target['ra'], target['dec']),
                                     name='EXPOSURES'))
        if 'WCS-TABLE' in cube:
            hdus.append(fits.BinTableHDU(cube['WCS-TABLE'].data, header=cube['WCS-TABLE'].header,
                                         name='WCS-TABLE'))
        tmp = out_path + '.tmp'
        fits.HDUList(hdus).writeto(tmp, overwrite=True)
        os.replace(tmp, out_path)
    return out_path, spec
